from collections import deque

from .formation import coherency_graph
from .model import AbilityDamage, AttackResolved, COHERENCY_DOUBLE_NEIGHBOURS, CoherencyLosses, ModelDamage, Unit
from .squadplay import occupied_models


def components(graph: dict[str, set[str]], alive: set[str], ranks: dict[str, int]):
    seen = set()
    for root in sorted(alive, key=ranks.__getitem__):
        if root in seen:
            continue
        pending = deque((root,))
        seen.add(root)
        result = []
        while pending:
            key = pending.popleft()
            result.append(key)
            neighbours = (graph[key] & alive) - seen
            pending.extend(sorted(neighbours, key=ranks.__getitem__))
            seen.update(neighbours)
        yield result


def largest_coherent(graph: dict[str, set[str]], alive: set[str], ranks: dict[str, int]) -> set[str]:
    if len(alive) <= 1:
        return alive
    # Any coherent set of 7+ belongs to a connected component of the graph's 2-core.
    core = alive.copy()
    while removed := {key for key in core if len(graph[key] & core) < 2}:
        core.difference_update(removed)
    large = [group for group in components(graph, core, ranks) if len(group) >= COHERENCY_DOUBLE_NEIGHBOURS]
    small = (group[:COHERENCY_DOUBLE_NEIGHBOURS - 1] for group in components(graph, alive, ranks))
    candidates = large or list(small)
    return set(min(candidates, key=lambda group: (-len(group), sorted(ranks[key] for key in group))))


def damage_events(unit: Unit, damage: AttackResolved | AbilityDamage,
                  preferences: tuple[str, ...] = ()) -> tuple[AttackResolved | AbilityDamage | CoherencyLosses, ...]:
    models = {model.model_id: model for model in unit.living_models}
    if len(set(preferences)) != len(preferences) or not set(preferences) <= models.keys():
        raise ValueError("casualty order must reference distinct living models of the target unit")
    ranks = {model.model_id: index for index, model in enumerate(sorted(models.values(), key=lambda model: (not model.roles, model.model_id)))}
    graph = coherency_graph({record[0]: record[3] for record in occupied_models(unit)}, unit.coherency_distance)
    survivors = set(models)
    wound = next((model for model in models.values() if model.damage_taken), None)
    preferences = deque(preferences)
    losses, casualties = [], []
    injuries: list[ModelDamage] = []
    amount = damage.damage_allocated if isinstance(damage, AttackResolved) else damage.amount
    applied_total = 0
    while amount and survivors:
        if wound is not None and preferences and preferences[0] != wound.model_id:
            raise ValueError("allocate damage to the already wounded model first")
        if wound is not None:
            choices = (wound.model_id,)
            wound = None
        else:
            choices = tuple(sorted(survivors, key=lambda key: (bool(models[key].roles), key)))
        kept = {key: largest_coherent(graph, survivors - {key}, ranks) if models[key].health <= amount else survivors
                for key in choices}
        least_extra = min(len(survivors - {key} - kept[key]) for key in choices)
        if preferences:
            key = preferences.popleft()
            if key not in choices:
                raise ValueError(f"casualty {key} is no longer eligible")
            if len(survivors - {key} - kept[key]) > least_extra:
                raise ValueError(f"choosing {key} would remove more models than necessary for coherency")
        else:
            key = next(key for key in choices if len(survivors - {key} - kept[key]) == least_extra)
        model = models[key]
        applied = min(model.health, amount)
        amount -= applied
        applied_total += applied
        injuries.append(ModelDamage(model_id=key, damage_taken=model.damage_taken + applied))
        if applied == model.health:
            casualties.append(key)
            losses.extend(sorted(survivors - {key} - kept[key]))
            survivors = kept[key]
    if preferences:
        raise ValueError("casualty order contains more models than the damage can reach")
    payload = {"model_damage": tuple(injuries), "removed_model_ids": tuple(casualties)}
    if isinstance(damage, AttackResolved):
        payload.update(damage_allocated=applied_total, target_damage_taken=unit.damage_taken + applied_total)
    else:
        payload["amount"] = applied_total
    committed = damage.model_copy(update=payload)
    return (committed, CoherencyLosses(unit_id=unit.id, model_ids=tuple(losses))) if losses else (committed,)
