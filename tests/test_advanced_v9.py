from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from arena import advanced_v9
from arena.attack_v8 import attack_profiles
from arena.engine import Engine
from arena.live import TerminalPlayer, choose_actions, run_match
from arena.model import (
    AllocateDamage, AttackAllocation, BeginManeuver, Banish, Counters, CounterCharge, CoveringFire,
    DeclareAttack, EndPhase, FinishCharge, FinishPowerThrough, InvokeAbility, ModelPosition, Move, PowerThrough,
    React, ReserveArrival, Ritual, SelectDamagePool, SetUpReserve, TerrainRegion,
    Unbind,
)
from arena.phase5a import AcceptancePlayer, fixture, unit
from arena.prompt import dynamic_context
from arena.replay import restore
from arena.tactics import Tactics
from arena.tts.scene import SceneLayout, delta, project


def submit(engine, command, **fields):
    state = engine.state
    side = fields.pop("side", choose_actions(engine).side)
    return engine.submit(command(id=f"test-{state.version}", side=side, window_id=state.window_id,
                                 state_version=state.version, **fields))


def opening(phase="shooting", **fields):
    state = fixture()
    return state.model_copy(update={"phase": phase, "turn": 1, "active_side": "red",
                                    "cp": Counters(red=4, blue=4), **fields})


def split():
    return tuple(AttackAllocation(model_id="r-bow/1", weapon_slot_id=slot, target_id=target, attack_count=count)
                 for slot, target, count in ((0,"b-ward",2),(0,"b-other",2),(1,"b-other",2)))


class AdvancedRulesTests(TestCase):
    def engine(self, state):
        return Engine(state, Random(0), lambda _: None)

    def test_split_allocates_exact_counts_and_rejects_duplicates(self):
        engine = self.engine(opening())
        for allocations in (split()[:-1], (*split(), split()[0]),
                            (*split()[:-1], split()[-1].model_copy(update={"weapon_slot_id":8}))):
            with self.assertRaises(ValueError):
                submit(engine, DeclareAttack, attacker_id="r-bow", allocations=allocations)
        commit = submit(engine, DeclareAttack, attacker_id="r-bow", allocations=split())
        self.assertEqual(commit.events[0].effect.allocations, split())
        self.assertEqual(choose_actions(engine).side, "red")

    def test_range_and_visibility_cannot_come_from_different_enemy_models(self):
        from arena.model import ModelWeapon, Obstacle, Weapon

        bow = ModelWeapon(name="bow", mode="ranged", weapon=Weapon(range=2.1, attacks=2, hit=3,wound=3,damage=1))
        shooter = unit("shooter","red",(5.,5.),weapons=(bow,))
        targets = unit("targets","blue",(8.,5.),extra=((8.,6.1),))
        screen = Obstacle(name="short wall",vertices=((6.2,4.8),(6.4,4.8),(6.4,5.2),(6.2,5.2)))
        state = opening()
        state = state.model_copy(update={"units":(shooter,targets),
                                         "board":state.board.model_copy(update={"obstacles":(screen,)})})
        self.assertEqual(attack_profiles(state,shooter,targets),())
        with self.assertRaisesRegex(ValueError,"no model"):
            submit(self.engine(state),DeclareAttack,attacker_id=shooter.id,target_id=targets.id)

    def test_split_all_dice_precede_ward_and_defence_is_targeted(self):
        engine = self.engine(opening())
        submit(engine, DeclareAttack, attacker_id="r-bow", allocations=split())
        submit(engine, React, choice="all_out_attack")
        submit(engine, React, choice="all_out_defence", target_id="b-ward")
        self.assertEqual([(mod.target_id, mod.scope) for mod in engine.state.modifiers],
                         [("r-bow","attack"),("b-ward","phase")])
        submit(engine, React, choice="pass")
        with patch.object(engine, "roll_d6", side_effect=lambda count: (4,)*count) as dice:
            with patch("arena.attack_v8.attack_profiles", side_effect=AssertionError("target filtering was repeated")):
                commit = submit(engine, React, choice="pass")
        self.assertEqual(dice.call_count, 9)
        pools = commit.events[-1].effect.pools
        self.assertEqual([p.target_id for p in pools], ["b-ward", "b-other"])
        self.assertEqual(pools[1].weapon_rolls[1].hit_modifier, 1)
        self.assertEqual([p.weapon_rolls[0].save_modifier for p in pools], [1,0])
        self.assertEqual(engine.state.get_unit("b-ward").health, 10)
        with patch.object(engine,"roll_d6",side_effect=lambda count: (1,)*count) as wards:
            submit(engine, SelectDamagePool, target_id="b-other")
        self.assertEqual(wards.call_args.args, (pools[1].amount,))
        self.assertEqual(engine.state.damage_window.damage.target_id, "b-other")
        with self.assertRaises(ValueError):
            submit(engine, SelectDamagePool, target_id="b-ward")
        submit(engine, AllocateDamage)
        self.assertEqual([p.target_id for p in engine.state.pools], ["b-ward"])
        submit(engine, SelectDamagePool, target_id="b-ward")
        if engine.state.damage_window:
            submit(engine, AllocateDamage)
        self.assertEqual(engine.state.pools, ())
        self.assertEqual([mod.target_id for mod in engine.state.modifiers], ["b-ward"])

    def test_guarded_hero_is_skipped_for_covering_fire_and_redeploy_blocks(self):
        state = opening(opponent_window=True)
        guns = state.get_unit("b-guns")
        hero = unit("hero","red",(8.8,10.),keywords=("HERO","INFANTRY"))
        bodyguard = unit("screen","red",(7.,10.))
        other = unit("farther","red",(22.,24.))
        state = state.model_copy(update={"units":(guns,hero,bodyguard,other)})
        self.assertEqual(advanced_v9.covering_targets(state, guns), ("farther",))
        self.assertEqual(advanced_v9.covering_targets(state.model_copy(update={"ran_units":(guns.id,)}),guns), ())
        engine = self.engine(state)
        submit(engine, CoveringFire, unit_id=guns.id,target_id="farther")
        self.assertFalse(engine.attack_order_available("blue", "all_out_attack"))
        submit(engine, React, choice="pass")
        self.assertTrue(engine.attack_order_available("red", "all_out_defence", "farther"))
        submit(engine, React, choice="pass")
        self.assertEqual(engine.state.pools[0].weapon_rolls[0].hit_modifier, -1)

    def test_garrison_uses_terrain_measurement_and_tied_target_is_choice(self):
        state = opening(opponent_window=True)
        guns = state.get_unit("b-guns")
        terrain = TerrainRegion(id="tower", kind="area",
                                vertices=((26.,9.),(28.,9.),(28.,11.),(26.,11.)))
        garrison = unit("garrison","red",(58.,35.),garrison_terrain_id="tower")
        other = unit("other","red",(17.5,10.))
        terrain_unit = unit("terrain","red",(20.,10.),faction_terrain=True).model_copy(update={"move":0.})
        state = state.model_copy(update={"units":(guns,garrison,other,terrain_unit),
            "board":state.board.model_copy(update={"terrain":(terrain,)})})
        self.assertEqual(set(advanced_v9.covering_targets(state, guns)), {"garrison","other"})

    def test_redeploy_records_run_for_the_later_shooting_window(self):
        from arena.model import FinishManeuver

        engine = self.engine(opening("move",opponent_window=True))
        submit(engine,BeginManeuver,unit_id="b-guns",maneuver="redeploy")
        submit(engine,FinishManeuver)
        self.assertIn("b-guns",engine.state.ran_units)
        self.assertNotIn("b-guns",engine.state.retreated_units)
        submit(engine,EndPhase)
        submit(engine,EndPhase)
        self.assertNotIn("covering_fire",[action.command.kind for action in choose_actions(engine).actions
                                           if getattr(action.command,"unit_id",None)=="b-guns"])

    def test_counter_charge_charges_once_and_failure_keeps_cost(self):
        state = opening("charge",opponent_window=True)
        for destination in (None,(33.15,22.)):
            engine = self.engine(state)
            with patch.object(engine,"roll_d6",return_value=(3,3)):
                submit(engine,CounterCharge,unit_id="b-charge")
            self.assertEqual(engine.state.cp.blue,2)
            submit(engine,FinishCharge,destination=destination)
            self.assertEqual("b-charge" in engine.state.charged_units,destination is not None)
            self.assertTrue(engine.state.opponent_window)
            with self.assertRaises(ValueError):
                submit(engine,CounterCharge,unit_id="b-low")

    def test_intervention_applies_minus_one_and_requires_strict_unbind(self):
        state = opening("hero",opponent_window=True)
        engine = self.engine(state)
        with patch.object(engine,"roll_d6",return_value=(3,3)):
            submit(engine,InvokeAbility,caster_id="b-wizard",target_id="b-wizard",ability_id="fixture-wither",intervention=True)
        self.assertEqual(engine.state.magic.total,5)
        self.assertEqual(engine.state.cp.blue,3)
        with patch.object(engine,"roll_d6",return_value=(2,3)):
            commit = submit(engine,Unbind,wizard_id="r-wizard")
        self.assertEqual(commit.events[0].effect.outcome,"counter_failed")
        self.assertIsNone(engine.state.magic)
        with self.assertRaises(ValueError):
            submit(engine,Banish,caster_id="r-wizard",target_id="b-wizard")
        with self.assertRaises(ValueError):
            submit(engine,InvokeAbility,caster_id="b-wizard",target_id="b-wizard",ability_id="fixture-wither",intervention=True)

    def test_intervention_prayer_uses_unmodified_one_rule(self):
        state = opening("hero",opponent_window=True, rituals=(Ritual(unit_id="b-wizard", points=2),))
        priest = state.get_unit("b-wizard").model_copy(update={"keywords":("PRIEST (1)",)})
        prayer = state.ability_pack.entries[0].model_copy(update={"kind":"prayer","threshold":5})
        state = state.model_copy(update={"units":tuple(priest if u.id == priest.id else u for u in state.units),
            "ability_pack":state.ability_pack.model_copy(update={"entries":(prayer,)})})
        for die, outcome, points in ((1,"ritual_lost",0),(2,"ritual_banked",3)):
            engine = self.engine(state)
            with patch.object(engine,"roll_d6",return_value=(die,)), patch.object(engine,"roll_die",return_value=2):
                commit = submit(engine,InvokeAbility,caster_id=priest.id,target_id=priest.id,ability_id=prayer.id,intervention=True)
            self.assertEqual(commit.events[1].effect.outcome,outcome)
            self.assertEqual(engine.state.rituals[0].points,points)

    def test_power_through_waits_for_movement_and_retains_enemy_occupancy(self):
        state = opening("end_turn",charged_units=("r-bruiser",))
        bruiser = unit("r-bruiser","red",(43.65,12.),8)
        state = state.model_copy(update={"units":tuple(bruiser if u.id==bruiser.id else u for u in state.units)})
        engine = self.engine(state)
        with patch.object(engine,"roll_die",return_value=3):
            submit(engine,PowerThrough,unit_id=bruiser.id,target_id="b-low")
        with self.assertRaises(ValueError):
            submit(engine,FinishPowerThrough,destination=(46.5,12.),formation="keep")
        with patch.object(engine,"roll_d6",side_effect=AssertionError("Ward before move")):
            commit = submit(engine,FinishPowerThrough,destination=(43.65,13.5))
        self.assertEqual([row.effect.kind for row in commit.events],
                         ["moved","power_through_finished","damage_pools_ready"])
        self.assertEqual(engine.state.get_unit("b-low").health,4)
        with patch.object(engine,"roll_d6",return_value=(6,1,1)):
            submit(engine,SelectDamagePool,target_id="b-low")
        self.assertEqual(engine.state.get_unit("b-low").health,2)
        submit(engine,EndPhase)
        self.assertEqual(choose_actions(engine).side,"blue")
        submit(engine,EndPhase)
        self.assertEqual(engine.state.phase,"score")

    def test_reserve_strict_distance_atomic_and_scene_slots(self):
        state = opening("move")
        arrival = state.get_unit("r-arrival")
        enemy = unit("enemy","blue",(20.,27.))
        state = state.model_copy(update={"units":(arrival,enemy)})
        engine = self.engine(state)
        layout = SceneLayout.build(state)
        initial = project(state,layout)
        self.assertIn("model/r-arrival/1",layout.slots)
        self.assertNotIn("model/r-arrival/1",initial.actors)
        for xy in ((10.,27.),(.25,27.)):
            with self.assertRaises(ValueError):
                submit(engine,SetUpReserve,unit_id=arrival.id,positions=(
                    ModelPosition(model_id="r-arrival/1",position=xy),))
        submit(engine,SetUpReserve,unit_id=arrival.id,positions=(
            ModelPosition(model_id="r-arrival/1",position=(9.9,27.)),))
        landed = project(engine.state,layout)
        self.assertIn("model/r-arrival/1",delta(initial,landed,"test")["upserts"])
        with self.assertRaises(ValueError):
            submit(engine,Move,unit_id=arrival.id,destination=(8.,27.))
        with self.assertRaises(ValueError):
            submit(engine,BeginManeuver,unit_id=arrival.id,maneuver="run")

    def test_reserve_full_platform_no_stop_and_seven_model_coherency(self):
        state = opening("move")
        reserve = unit("squad","red",(0.,0.), extra=((0.,0.),)*6, location="reserve", reserve_arrival=ReserveArrival())
        enemy = unit("enemy","blue",(42.,36.))
        platform = TerrainRegion(id="platform",kind="platform",elevation=2.,
                                 vertices=((4.,4.),(12.,4.),(12.,12.),(4.,12.)))
        no_stop = TerrainRegion(id="slope",kind="unstable",height=2.,
                                vertices=((4.,14.),(12.,14.),(12.,17.),(4.,17.)))
        state = state.model_copy(update={"units":(reserve,enemy),
            "board":state.board.model_copy(update={"terrain":(platform,no_stop)})})
        def poses(points):
            return tuple(ModelPosition(model_id=model.model_id,position=p) for model,p in zip(reserve.models,points))
        chain = tuple((5.+i*1.05,6.) for i in range(7))
        rectangle = ((5.,6.),(6.05,6.),(7.1,6.),(8.15,6.),(5.,7.05),(6.05,7.05),(7.1,7.05))
        with self.assertRaisesRegex(ValueError,"needs 2 neighbours"):
            advanced_v9.reserve_placement(state,reserve,poses(chain))
        with self.assertRaises(ValueError):
            advanced_v9.reserve_placement(state,reserve,poses(((4.2,6.),*rectangle[1:])))
        with self.assertRaises(ValueError):
            advanced_v9.reserve_placement(state,reserve,poses(tuple((x,y+9.) for x,y in rectangle)))
        self.assertEqual({p.elevation for p in advanced_v9.reserve_placement(state,reserve,poses(rectangle))},{2.})

    def test_power_through_bans_new_engagement_and_requires_warscroll_health(self):
        state = opening("end_turn", charged_units=("r-bruiser",))
        bruiser = unit("r-bruiser","red",(43.65,12.),8)
        newcomer = unit("new","blue",(43.65,17.))
        state = state.model_copy(update={"units":(bruiser,newcomer,state.get_unit("b-low"))})
        engine = self.engine(state)
        submit(engine,PowerThrough,unit_id=bruiser.id,target_id="b-low")
        with self.assertRaises(ValueError):
            submit(engine,FinishPowerThrough,destination=(43.65,14.4))
        self.assertIsNotNone(engine.state.power_through)
        mixed = unit("mixed","blue",(7.,8.),4,extra=((8.2,8.),))
        mixed = mixed.model_copy(update={"models":(mixed.models[0],mixed.models[1].model_copy(update={"max_health":6})),
                                         "max_health":10})
        with self.assertRaisesRegex(ValueError,"explicit"):
            advanced_v9.health_characteristic(mixed)
        self.assertEqual(advanced_v9.health_characteristic(mixed.model_copy(update={"health_characteristic":5})),5)

    def test_covering_fire_skips_obscured_and_out_of_range_units(self):
        state = opening(opponent_window=True)
        guns = state.get_unit("b-guns")
        forest = TerrainRegion(id="forest",kind="area",obscuring=True,
                               vertices=((15.,7.),(19.,7.),(19.,13.),(15.,13.)))
        hidden = unit("hidden","red",(17.,10.))
        open_enemy = unit("visible","red",(22.,24.))
        unreachable = unit("far","red",(59.,40.))
        state = state.model_copy(update={"units":(guns,hidden,open_enemy,unreachable),
             "board":state.board.model_copy(update={"terrain":(forest,)})})
        self.assertEqual(advanced_v9.covering_targets(state,guns),("visible",))

    def test_expiry_applies_only_to_deploy_source_at_start_of_four(self):
        state = opening("score",turn=6,battle_round=3)
        engine = self.engine(state)
        commit = submit(engine,EndPhase)
        effects = [row.effect.kind for row in commit.events]
        self.assertGreater(effects.index("reserve_destroyed"), effects.index("round_started"))
        self.assertEqual(engine.state.get_unit("r-wait").location,"lost_reserve")
        self.assertNotIn("model/r-wait/1",project(engine.state,SceneLayout.build(state)).actors)
        state = state.model_copy(update={"battleplan":state.battleplan.model_copy(update={"rounds":3})})
        engine = self.engine(state)
        self.assertNotIn("reserve_destroyed",[row.effect.kind for row in submit(engine,EndPhase).events])

    def test_imported_reserve_has_no_deployment_footprint(self):
        from arena.demo import load_battle
        from arena.model import Battleplan
        from arena.squadplay import occupied_models

        roster = Path("arena/fixtures/new_recruit/stormcast-380.json")
        active = load_battle(Battleplan(), red_roster=roster)
        unit_id = active.units[0].id
        reserved = load_battle(Battleplan(), red_roster=roster, reserve_rules={unit_id:ReserveArrival()})
        self.assertEqual(reserved.get_unit(unit_id).location,"reserve")
        self.assertEqual(occupied_models(reserved.get_unit(unit_id)),())
        self.assertEqual([m.model_id for m in reserved.get_unit(unit_id).models],
                         [m.model_id for m in active.get_unit(unit_id).models])

    def test_v9_tool_context_hides_offboard_targets(self):
        state = opening("shooting")
        tools = Tactics(choose_actions(self.engine(state)))
        self.assertNotIn("r-wait",tools.assess_threat_map()["units"])
        row = next(row for row in dynamic_context(tools.decision)["units"] if row["id"] == "r-wait")
        self.assertEqual(row,{"id":"r-wait","status":"reserve"})


class AdvancedIntegrationTests(IsolatedAsyncioTestCase):
    async def test_terminal_split_json(self):
        engine = Engine(opening(), Random(0), lambda _: None)
        import json
        text = "split r-bow " + json.dumps([row.model_dump() for row in split()])
        proposal = await TerminalPlayer(lambda _: text).choose(choose_actions(engine), "")
        self.assertEqual(proposal.command.allocations, split())
        engine.submit(proposal.command)

    async def test_five_rounds_restore_to_identical_state(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "replay.jsonl"
            final, _ = await run_match(path, {side: AcceptancePlayer() for side in ("red","blue")}, 12, initial=fixture())
            with patch.object(Engine,"roll_d6",side_effect=AssertionError("replay re-rolled dice")):
                self.assertEqual(restore(path),final)
            self.assertEqual((final.rules_revision,final.battle_round,final.turn,final.phase),(9,5,10,"complete"))
