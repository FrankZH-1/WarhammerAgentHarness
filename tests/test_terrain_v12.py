import asyncio
import json
import unittest

from shapely.geometry import box

from arena import attack_v8, primitives_v12 as rules, season_v10, terrain_v12 as terrain
from arena.battle import decision_side, movement, validate_charge
from arena.geometry import validate_path
from arena.judge import compile_exports
from arena.live import choose_actions
from arena.magic import ability_actions, spec_for
from arena.model import (
    ActivateAbility, AllocateDamage, ArmyTraitGrant, BaseSize, BeginCharge, BeginFight, BeginManeuver,
    ChoosePriority, EndRoundAbilities, FactionTerrainProfile, FinishCharge, FinishManeuver, FinishPowerThrough,
    InvokeAbility, ModelPosition, ModelWeapon, Move, PileIn, PlaceFactionTerrain, PowerThrough, ReviewedRule,
    TerrainPlacement, TerrainSetup, TurnStarted, UnitDestroyed, UseTunnels, UseVermintide, Weapon,
)
from arena.new_recruit import import_roster
from arena.phase5a import unit
from arena.phase5b import ROSTERS
from arena.phase5d import SWORD
from arena.squadplay import effective_weapon_range, in_combat, update_models
from arena.tactics import Tactics
from arena.terrain_geometry import effective_board, shape
from arena.terrain_transit import crossings, crosses
from arena.formation import BasePose
from arena.tts.scene import SceneLayout, project
from test_primitives_v12 import fixture, reviewed, select, flag
from test_warscroll_v11 import DiceEngine, damaged, fold, submit


def profile(side="blue", key=None, portal=False, width=1., length=1.25):
    return FactionTerrainProfile(id=key or f"{side}:terrain", side=side,
        name="Synthetic Stormreach Portal" if portal else "Gnawhole",
        kind="synthetic_portal" if portal else "gnawhole",
        footprint=((-width, -length), (width, -length), (width, length), (-width, length)),
        footprint_source="synthetic" if portal else "measured", max_health=12 if portal else 6, save=4,
        keywords=("FACTION TERRAIN", "STORMCAST ETERNALS" if portal else "SKAVEN"),
        impassable=portal, pass_across=not portal, transit_damage=None if portal else "volatile_ground")


def terrain_rule(profile, ability):
    review = rules.REVIEWED[ability]
    return ReviewedRule(id=ability, side=profile.side, owner_id=profile.id, source_hash=review.digest)


def table(*units, profiles=(), extra_rules=(), **changes):
    return fixture(*units, rules=(*extra_rules, *(terrain_rule(p, a) for p in profiles if p.kind == "gnawhole"
                                                  for a in (rules.VOLATILE,rules.TUNNELS,rules.VERMINTIDE))),
                   terrain_profiles=profiles, **changes)


def hole(at=(11.,8.), side="blue", key=None, width=1.):
    p = profile(side, width=width)
    return terrain.construct(p, at, 0., key or p.id)


def mover(at=(8.,8.), *, legacy=False, **kwargs):
    piece = flag(unit("r", "red", at, weapons=(SWORD,), **kwargs), move=12.)
    return flag(piece, models=()) if legacy else piece


def resolve_all(engine):
    result = []
    while engine.state.damage_plan:
        if engine.state.damage_window:
            result.extend(submit(engine, AllocateDamage))
        else:
            result.extend(event.effect for event in select(engine).events)
    return result


class ImportAndGeometryTests(unittest.TestCase):
    def test_import_and_directory_are_opt_in_and_keep_normal_roster(self):
        legacy = import_roster(ROSTERS[1].read_bytes(),"blue")
        v12 = import_roster(ROSTERS[1].read_bytes(),"blue",include_faction_terrain=True)
        self.assertIn("Faction terrain: Gnawhole", legacy.prepared.export.deferred)
        self.assertFalse(legacy.faction_terrain)
        self.assertEqual(tuple(v12.profiles),tuple(legacy.profiles))
        self.assertEqual(v12.prepared.export.points,380)
        p, = v12.faction_terrain
        self.assertEqual((p.id,p.max_health,p.save,p.footprint_source),("blue:5fo6mop",6,4,"approximate"))
        pack = asyncio.run(compile_exports(*ROSTERS,"v12",rules_revision=12))
        self.assertEqual({r.id for r in pack.reviewed_rules if r.owner_id == p.id},
                         {rules.VOLATILE,rules.TUNNELS,rules.VERMINTIDE})

    def test_bad_profile_fails_with_diagnostic(self):
        data = json.loads(ROSTERS[1].read_text())
        def nodes(node):
            yield node
            for child in (*node.get("selections",()),*node.get("forces",())):
                yield from nodes(child)
        n = next(row for row in nodes(data["roster"]) if row.get("id") == "5fo6mop")
        n["name"] = "Unsupported"
        with self.assertRaisesRegex(ValueError,"unreviewed faction terrain profile"):
            import_roster(json.dumps(data).encode(),"blue",include_faction_terrain=True)

    def test_initial_territory_and_measured_footprint(self):
        p = profile()
        state = table(unit("b","blue",(9.,39.),keywords=("SKAVEN",)),mover(),profiles=(p,))
        setup = TerrainSetup(placements=(TerrainPlacement(profile_id=p.id,position=(10.,29.)),))
        with self.assertRaisesRegex(ValueError,"friendly territory"):
            terrain.configure(state,(p,),setup)
        initial = setup.model_copy(update={"placements":(TerrainPlacement(profile_id=p.id,position=(10.,35.)),),
                                          "measured_footprints":{p.id:((-2.,-1.),(2.,-1.),(2.,1.),(-2.,1.))}})
        configured = terrain.configure(state,(p,),initial)
        self.assertEqual(configured.units[-1].terrain_profile.footprint_source,"measured")
        self.assertEqual(shape(configured.units[-1]).bounds,(8,34,12,36))

    def test_live_snapshot_cache_distinguishes_pose_and_destroyed_at_same_version(self):
        h=hole()
        state=table(h,mover(),profiles=(h.terrain_profile,))
        moved=state.model_copy(update={"units":(flag(h,position=(15.,8.)),state.units[1])})
        dead=state.model_copy(update={"units":(flag(h,damage_taken=6),state.units[1])})
        self.assertEqual(state.version,moved.version)
        self.assertNotEqual(effective_board(state),effective_board(moved))
        self.assertIs(effective_board(dead),state.board)
        self.assertEqual(len(attack_v8.AttackGeometry(state).terrain),len(attack_v8.AttackGeometry(dead).terrain)+1)

    def test_legacy_circle_passes_but_never_lands_and_portal_requires_fly(self):
        h=hole()
        red=mover(legacy=True)
        state=table(h,red,profiles=(h.terrain_profile,),phase="move")
        self.assertEqual(validate_path(state,red,(15.,8.)),0)
        with self.assertRaises(ValueError):
            validate_path(state,red,h.position)
        p=profile(portal=True)
        portal=terrain.construct(p,h.position,0.,p.id)
        state=table(portal,red,profiles=(p,),phase="move")
        with self.assertRaises(ValueError):
            validate_path(state,red,(15.,8.))
        flying=flag(red,keywords=("FLY",))
        self.assertEqual(validate_path(state,flying,(15.,8.)),0)
        with self.assertRaises(ValueError):
            validate_path(state,flying,h.position)

    def test_static_terrain_contact_is_phase_specific(self):
        h=hole()
        red=mover((9.4,8.))
        state=table(h,red,profiles=(h.terrain_profile,),phase="charge")
        validate_charge(state,red)
        self.assertFalse(in_combat(state,red,3.))
        self.assertTrue(in_combat(state.model_copy(update={"phase":"combat"}),red,3.))

    def test_charge_can_finish_half_inch_from_polygon_edge(self):
        h=hole()
        red=mover((8.,8.))
        e=DiceEngine(table(h,red,profiles=(h.terrain_profile,),phase="charge"),(3,3))
        submit(e,BeginCharge,unit_id=red.id)
        submit(e,FinishCharge,destination=(9.,8.))
        self.assertIn(red.id,e.state.charged_units)

    def test_destroyed_terrain_no_longer_has_geometry_or_kill_credit(self):
        h=hole()
        red=mover()
        state=table(h,red,profiles=(h.terrain_profile,),phase="shooting")
        from arena.model import AbilityDamage, RecordedEvent
        from arena.warscroll_v11 import destruction
        damage=AbilityDamage(target_id=h.id,amount=6,rolls=(),ward_rolls=())
        after=fold(state,damage)
        death=destruction(state,after,RecordedEvent(seq=1,effect=damage))
        self.assertEqual(death.kind,"faction_terrain_destroyed")
        after=fold(after,death)
        self.assertFalse(after.destruction_history)
        self.assertEqual(validate_path(after,red,h.position),0)
        summoned=flag(h,terrain_profile=None,faction_terrain=False,summons="fixture")
        old=state.model_copy(update={"units":(summoned,red)})
        self.assertIsNone(destruction(old,fold(old,damage),RecordedEvent(seq=1,effect=damage)))


class TransitTests(unittest.TestCase):
    def runner(self,red,h,phase="move",dice=(2,2),**kwargs):
        return DiceEngine(table(h,red,profiles=(h.terrain_profile,),phase=phase,**kwargs),dice)

    def test_normal_move_and_forecast_consume_no_rng_in_preview(self):
        h=hole()
        red=mover(ward=5)
        e=self.runner(red,h,dice=(3,5,1,6))
        before=e._rng.getstate()
        preview=Tactics(choose_actions(e)).validate_and_repair_move(unit_id=red.id,destination=(15.,8.))
        self.assertEqual(preview["transit_hazards"]["sources"][0]["terrain_id"],h.id)
        self.assertAlmostEqual(preview["transit_hazards"]["expected_mortal_damage_after_ward"],10/9)
        self.assertEqual(before,e._rng.getstate())
        submit(e,Move,unit_id=red.id,destination=(15.,8.))
        rows=resolve_all(e)
        self.assertEqual([x.die for x in rows if x.kind=="transit_hazard_rolled"],[3])
        self.assertEqual(e.state.get_unit(red.id).damage_taken,1)

    def test_run_and_redeploy_both_trigger_and_keep_original_phase(self):
        for kind in ("run","redeploy"):
            with self.subTest(kind=kind):
                h=hole()
                red=mover((8.,8.))
                e=self.runner(red,h,active_side="blue" if kind=="redeploy" else "red",opponent_window=kind=="redeploy",
                              dice=(6,2))
                submit(e,BeginManeuver,unit_id=red.id,maneuver=kind)
                submit(e,FinishManeuver,destination=(13.,8.))
                self.assertTrue(any(x.kind=="transit_hazard_rolled" for x in resolve_all(e)))
                self.assertEqual(e.state.phase,"move")
                self.assertEqual(e.state.opponent_window,kind=="redeploy")

    def test_retreat_body_finishes_before_hazard_roll(self):
        h=hole()
        red=mover((8.,8.),health=8)
        foe=unit("foe","blue",(6.,8.))
        e=DiceEngine(table(red,h,foe,profiles=(h.terrain_profile,),phase="move"),(2,3))
        submit(e,BeginManeuver,unit_id=red.id,maneuver="retreat")
        submit(e,FinishManeuver,destination=(14.,8.))
        first=[x.effect for x in select(e).events]
        self.assertFalse(any(x.kind=="transit_hazard_rolled" for x in first))
        self.assertEqual(e.state.get_unit(red.id).damage_taken,2)
        self.assertTrue(any(x.kind=="transit_hazard_rolled" for x in resolve_all(e)))
        self.assertEqual(e.state.get_unit(red.id).damage_taken,5)

    def test_charge_keeps_success_even_if_terrain_kills(self):
        for hp in (2,6):
            with self.subTest(hp=hp):
                h=hole((11.,8.))
                red=mover((8.,8.),health=hp)
                foe=unit("foe","blue",(16.1,8.))
                e=DiceEngine(table(red,h,foe,profiles=(h.terrain_profile,),phase="charge"),(4,4,3))
                submit(e,BeginCharge,unit_id=red.id)
                submit(e,FinishCharge,destination=(14.8,8.))
                resolve_all(e)
                self.assertTrue(e.state.turn_ledger.charged_units)
                self.assertIsNone(e.state.charge)
                self.assertEqual(e.state.get_unit(red.id).on_field,hp==6)

    def test_pile_in_manual_survival_or_single_fight_finish(self):
        for die in (2,3):
            with self.subTest(die=die):
                h=hole((11.,8.5),width=.6)
                red=mover((9.65,8.),extra=((9.65,9.05),),health=1 if die==3 else 2)
                e=self.runner(red,h,phase="combat",dice=(die,),fight_tier="open",choose_casualties=True)
                submit(e,BeginFight,unit_id=red.id)
                submit(e,PileIn,target_id=h.id,destination=(12.1,8.525))
                select(e)
                self.assertIsNotNone(e.state.damage_window)
                self.assertTrue(e.state.fight)
                events=submit(e,AllocateDamage,model_ids=(red.models[-1].model_id,))
                if die==3:
                    self.assertEqual(sum(x.kind=="fight_finished" for x in events),1)
                    self.assertIsNone(e.state.fight)
                else:
                    self.assertEqual(e.state.decision_kind,"fight_target")

    def test_power_through_base_damage_then_crossing(self):
        h=hole()
        red=mover((9.,8.),health=8)
        foe=unit("foe","blue",(7.2,8.),health=4)
        e=DiceEngine(table(h,red,foe,profiles=(h.terrain_profile,),phase="end_turn",charged_units=(red.id,)),(2,3))
        submit(e,PowerThrough,unit_id=red.id,target_id=foe.id)
        submit(e,FinishPowerThrough,destination=(14.,8.))
        select(e)
        self.assertEqual(e.state.get_unit(foe.id).damage_taken,2)
        resolve_all(e)
        self.assertEqual(e.state.get_unit(red.id).damage_taken,3)

    def test_flying_two_holes_roll_separately_multimodel_cross_once(self):
        first=hole((11.,8.))
        second=hole((15.,8.),key="second")
        red=mover((8.,8.),extra=((8.,9.05),),keywords=("FLY",))
        e=DiceEngine(table(red,first,second,profiles=(first.terrain_profile,),phase="move"),(1,2))
        submit(e,Move,unit_id=red.id,destination=(18.,8.525))
        self.assertEqual(decision_side(e.state),"blue")
        rolls=[effect for effect in resolve_all(e) if effect.kind=="transit_hazard_rolled"]
        self.assertEqual([(x.terrain_id,x.die) for x in rolls],[(first.id,1),(second.id,2)])

    def test_pure_tangent_and_oval_rotation(self):
        circle=BaseSize(length_mm=25.4,width_mm=25.4)
        oval=BaseSize(length_mm=76.2,width_mm=25.4)
        self.assertFalse(crosses(circle,BasePose(position=(0.,0.)),BasePose(position=(4.,0.)),box(1,.5,3,2)))
        self.assertTrue(crosses(oval,BasePose(position=(0.,0.),angle_degrees=0),
            BasePose(position=(0.,0.),angle_degrees=90),box(.7,.7,1.2,1.2)))

    def test_friendly_and_destroyed_holes_and_relocation_never_trigger(self):
        h=hole(side="red")
        red=mover()
        state=table(h,red,profiles=(h.terrain_profile,),phase="move")
        event=movement(state,red,(14.,8.),(),12.)
        self.assertFalse(crossings(state,event))
        opposite=hole()
        dead=flag(opposite,damage_taken=6)
        state=table(dead,red,profiles=(opposite.terrain_profile,),phase="move")
        self.assertFalse(crossings(state,event))


class AbilityTests(unittest.TestCase):
    def test_tunnels_uses_distinct_living_destination_and_preserves_model(self):
        first=hole((9.,8.))
        second=hole((22.,8.),key="second")
        skaven=damaged(unit("skaven","blue",(12.,8.),keywords=("SKAVEN",)),2)
        e=DiceEngine(table(first,second,skaven,profiles=(first.terrain_profile,),phase="move",active_side="blue"))
        arguments=dict(source_terrain_id=first.id,target_unit_id=skaven.id,positions=terrain.translated(skaven,(25.,8.)))
        before=e.state
        rng=e._rng.getstate()
        with self.assertRaises(ValueError):
            submit(e,UseTunnels,dest_terrain_id=first.id,**arguments)
        self.assertEqual(e.state,before)
        submit(e,UseTunnels,dest_terrain_id=second.id,**arguments)
        placed=e.state.get_unit(skaven.id)
        self.assertEqual((placed.position,placed.models[0].model_id,placed.health),((25.,8.),skaven.models[0].model_id,3))
        self.assertIn(skaven.id,e.state.turn_ledger.setup_units)
        self.assertEqual(rng,e._rng.getstate())
        with self.assertRaises(ValueError):
            submit(e,Move,unit_id=skaven.id,destination=(26.,8.))

    def test_tunnels_uses_source_limit_and_destination_whole_range(self):
        first=hole((9.,8.))
        second=hole((22.,8.),key="second")
        a=unit("a","blue",(12.,8.),keywords=("SKAVEN",))
        b=unit("b","blue",(12.,10.),keywords=("SKAVEN",))
        e=DiceEngine(table(first,second,a,b,profiles=(first.terrain_profile,),phase="move",active_side="blue"))
        fields=dict(source_terrain_id=first.id,dest_terrain_id=second.id)
        with self.assertRaisesRegex(ValueError,"wholly within"):
            submit(e,UseTunnels,target_unit_id=a.id,positions=terrain.translated(a,(29.,8.)),**fields)
        submit(e,UseTunnels,target_unit_id=a.id,positions=terrain.translated(a,(25.,8.)),**fields)
        with self.assertRaisesRegex(ValueError,"unused source"):
            submit(e,UseTunnels,target_unit_id=b.id,positions=terrain.translated(b,(25.,10.)),**fields)

    def test_synthetic_portal_supports_single_source_global_relocation(self):
        p=profile("red",portal=True)
        portal=terrain.construct(p,(10.,8.),0.,p.id)
        warrior=unit("warrior","red",(13.,8.),keywords=("STORMCAST ETERNALS",))
        enemy=unit("enemy","blue",(46.,39.))
        e=DiceEngine(table(portal,warrior,enemy,profiles=(p,),phase="move"))
        with self.assertRaises(ValueError):
            submit(e,UseTunnels,source_terrain_id=portal.id,target_unit_id=warrior.id,
                   positions=terrain.translated(warrior,(43.,38.)))
        events=submit(e,UseTunnels,source_terrain_id=portal.id,target_unit_id=warrior.id,
                      positions=terrain.translated(warrior,(39.,10.)))
        self.assertFalse(any(x.kind=="transit_hazard_rolled" for x in events))
        self.assertEqual(e.state.get_unit(warrior.id).position,(39.,10.))

    def vermintide_fixture(self, role):
        first=hole((12.,8.))
        second=hole((22.,8.),key="second")
        rifle=ModelWeapon(name="Warplock Jezzails",mode="ranged",weapon=Weapon(range=18,attacks=1,hit=4,wound=4,damage=1))
        original=unit("blue:unit","blue",(16.,8.),extra=((17.1,8.),(18.2,8.),(19.3,8.)),
                      keywords=("SKAVEN","INFANTRY"),weapons=(rifle,))
        original=update_models(original,(original.models[0].model_copy(update={"roles":("Champion",)}),*original.models[1:]))
        death=UnitDestroyed(unit_id=original.id,side="blue",keywords=original.keywords,cause="attack",source_seq=1)
        state=table(first,second,damaged(original,5,5,5,5),profiles=(first.terrain_profile,),
                    extra_rules=(reviewed(role,"blue",original.id),),phase="end_turn",active_side="blue",
                    destruction_history=(death,))
        ids=(original.models[0].model_id,original.models[2].model_id)
        fields=dict(source_terrain_id=first.id,target_unit_id=original.id,dest_terrain_id=second.id,
                    selected_model_ids=ids,positions=tuple(ModelPosition(model_id=key,position=(25.+i*1.1,8.))
                                                           for i,key in enumerate(ids)))
        return DiceEngine(state,(3,)),original,fields

    def test_vermintide_atomic_cp_roster_roles_and_grave_keys(self):
        e,original,fields=self.vermintide_fixture(rules.SNIPERS)
        layout=SceneLayout.build(e.state)
        self.assertIn(f"model/{terrain.replacement_model_id(original.id,2)}",layout.slots)
        self.assertNotIn(f"unit/{fields['source_terrain_id']}",layout.slots)
        before=e.state
        with self.assertRaises(ValueError):
            submit(e,UseVermintide,**(fields|{"positions":()}))
        self.assertEqual(e.state,before)
        with self.assertRaises(ValueError):
            submit(e,UseVermintide,**(fields|{"positions":(ModelPosition(model_id=fields["selected_model_ids"][0],
                position=(22.,8.)),fields["positions"][1])}))
        self.assertEqual(e.state,before)
        submit(e,UseVermintide,**fields)
        replacement=e.state.get_unit(terrain.replacement_id(original.id))
        self.assertTrue(replacement.is_replacement)
        self.assertEqual((replacement.max_health,replacement.health),(10,10))
        self.assertEqual(replacement.models[0].roles,("Champion",))
        self.assertEqual(e.state.cp.blue,before.cp.blue-1)
        self.assertIn(replacement.id,e.state.turn_ledger.setup_units)
        self.assertIn(f"model/{replacement.models[0].model_id}",project(e.state,layout).actors)
        with self.assertRaises(ValueError):
            submit(e,UseVermintide,**fields)

    def test_jezzail_replacement_rebinds_snipers_next_turn(self):
        e,original,fields=self.vermintide_fixture(rules.SNIPERS)
        submit(e,UseVermintide,**fields)
        replacement=e.state.get_unit(terrain.replacement_id(original.id))
        e.state=fold(e.state,TurnStarted(side="blue")).model_copy(update={"phase":"shooting"})
        self.assertTrue(rules.sniper_available(e.state,replacement))
        events=submit(e,ActivateAbility,ability_id=rules.SNIPERS,source_id=replacement.id)
        self.assertEqual(events[0].source_id,replacement.id)
        self.assertEqual(effective_weapon_range(e.state,replacement,replacement.models[0].weapons[0]),24)

    def test_clanrat_replacement_rebinds_seething_swarm_and_its_model_cap(self):
        ability="458f-fce-ae73-9aa6"
        e,original,fields=self.vermintide_fixture(ability)
        submit(e,UseVermintide,**fields)
        replacement=e.state.get_unit(terrain.replacement_id(original.id))
        hurt=damaged(replacement,0,5)
        e.state=e.state.model_copy(update={"units":tuple(hurt if u.id==hurt.id else u for u in e.state.units)})
        self.assertEqual(spec_for(e.state,hurt,ability).owner_id,hurt.id)
        self.assertTrue(any(row[2].get("caster_id")==hurt.id for row in ability_actions(e.state,"blue")))
        submit(e,InvokeAbility,ability_id=ability,caster_id=hurt.id,target_id=hurt.id)
        healed=e.state.get_unit(hurt.id)
        self.assertEqual((len(healed.models),len(healed.living_models)),(2,2))
        self.assertFalse(terrain.replaceable(healed))

    def test_round_window_priority_cp_and_skip(self):
        red=unit("red","red",(42.,8.),keywords=("SKAVEN",))
        blue=unit("blue","blue",(48.,38.),keywords=("SKAVEN",))
        profiles=(profile("red"),profile("blue"))
        grants=tuple(ArmyTraitGrant(side=p.side,reviewed_rule_key=terrain.SPLINTERS) for p in profiles)
        e=DiceEngine(table(red,blue,profiles=profiles,phase="priority",turn=0,army_traits=grants,
                           initial_control_resolved=True))
        events=submit(e,ChoosePriority,first_side="blue")
        self.assertEqual([x.kind for x in events],["priority_decided","underdog_determined","cp_changed","cp_changed","round_abilities_changed"])
        self.assertEqual((e.state.cp.red,e.state.cp.blue),(4,4))
        self.assertEqual(decision_side(e.state),"blue")
        submit(e,EndRoundAbilities)
        self.assertEqual(decision_side(e.state),"red")
        submit(e,EndRoundAbilities)
        self.assertEqual((e.state.phase,e.state.active_side,e.state.turn),("hero","blue",1))

    def test_round_place_explicit_and_new_id_after_destruction(self):
        b=unit("b","blue",(49.,38.),keywords=("SKAVEN",))
        r=unit("r","red",(49.,8.))
        p=profile()
        state=table(r,b,profiles=(p,),phase="priority",turn=0,initial_control_resolved=True,
                    army_traits=(ArmyTraitGrant(side="blue",reviewed_rule_key=terrain.SPLINTERS),))
        e=DiceEngine(state)
        submit(e,ChoosePriority,first_side="red")
        with self.assertRaises(ValueError):
            submit(e,PlaceFactionTerrain,rule_key=terrain.SPLINTERS,position=(30.,22.))
        events=submit(e,PlaceFactionTerrain,rule_key=terrain.SPLINTERS,position=(5.,32.))
        first=events[0].unit
        dead=flag(first,damage_taken=6)
        later=e.state.model_copy(update={"units":(r,b,dead),"battle_round":2})
        candidate=terrain.new_hole(later,"blue",first.position,0.)
        self.assertNotEqual(candidate.id,dead.id)
        self.assertEqual(len(terrain.holes(later,"blue")),0)
        with self.assertRaises(ValueError):
            terrain.new_hole(later,"red",(5.,32.),0.)
        three=tuple(terrain.construct(p,(5.,32.+i),0.,f"{i}") for i in range(3))
        self.assertFalse(terrain.can_place(later.model_copy(update={"units":(r,b,*three)}),"blue"))

    def test_no_eligible_round_ability_goes_straight_to_turn(self):
        e=DiceEngine(table(unit("b","blue",(49.,38.)),mover(),phase="priority",turn=0,initial_control_resolved=True))
        events=submit(e,ChoosePriority,first_side="red")
        self.assertEqual(events[-1].kind,"turn_started")
        self.assertIsNone(e.state.round_abilities)


class TerrainBoundaryTests(unittest.TestCase):
    def test_dynamic_cover_disappears_without_a_version_change(self):
        terrain_piece=hole((11.,8.))
        gun=ModelWeapon(name="test bow",mode="ranged",weapon=Weapon(range=20,attacks=1,hit=4,wound=4,damage=1))
        attacker=unit("red","red",(5.,8.),weapons=(gun,))
        defender=unit("blue","blue",(16.,8.))
        state=table(terrain_piece,attacker,defender,profiles=(terrain_piece.terrain_profile,),phase="shooting")
        self.assertEqual(attack_v8.attack_profiles(state,attacker,defender)[0][2],-1)
        dead=state.model_copy(update={"units":(flag(terrain_piece,damage_taken=6),attacker,defender)})
        self.assertEqual(attack_v8.attack_profiles(dead,attacker,defender,attack_v8.AttackGeometry(dead))[0][2],0)

    def test_splinters_threshold_and_no_legacy_one_inch_friendly_gap(self):
        p=profile()
        friend=unit("friend","blue",(36.7,10.),keywords=("SKAVEN",))
        enemy=unit("enemy","red",(1.,1.))
        state=table(friend,enemy,profiles=(p,),army_traits=(ArmyTraitGrant(side="blue",reviewed_rule_key=terrain.SPLINTERS),))
        edge=31.+3.+40/50.8
        with self.assertRaisesRegex(ValueError,"objective marker"):
            terrain.new_hole(state,"blue",(edge,10.),0.)
        passed=terrain.new_hole(state,"blue",(edge+.01,10.),0.)
        self.assertLess(shape(passed).distance(box(36.2,9.5,37.2,10.5)),1.)

    def test_melee_destruction_of_a_terrain_does_not_credit_season_tactics(self):
        from arena.model import AttackResolved
        terrain_piece=hole()
        red=mover()
        state=table(terrain_piece,red,profiles=(terrain_piece.terrain_profile,),phase="combat")
        effect=AttackResolved(target_id=terrain_piece.id,melee_attacker_id=red.id,hit_rolls=(),wound_rolls=(),
                              save_rolls=(),ward_rolls=(),damage_pool=6,blocked_damage=0,damage_allocated=6,target_damage_taken=6)
        self.assertFalse(fold(state,effect).turn_ledger.melee_kills)

    def test_removed_manifestation_in_old_history_never_crashes_vengeance(self):
        red=unit("red","red",(3.,3.),keywords=("WARRIOR CHAMBER",))
        removed=UnitDestroyed(unit_id="missing-summon",side="red",keywords=red.keywords,cause="ability",source_seq=1)
        state=table(red,destruction_history=(removed,))
        self.assertFalse(rules.DestroyedFriendlyUnit(keyword="WARRIOR CHAMBER").matches(state,red))
