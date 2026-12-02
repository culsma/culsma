from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum

from culsma.runtime.material.snapshot import copy_material_snapshot


class SnapshotKind(str, Enum):
    WATER = 'water'


class CustomLedger(dict):
    def __deepcopy__(self, memo):
        result = type(self)()
        memo[id(self)] = result
        result.update(deepcopy(dict(self), memo))
        result['copied_by_extension'] = True
        return result


@dataclass
class ExtensionValue:
    ledger: dict


def test_snapshot_isolates_nested_material_and_keeps_shared_references():
    components = [{'volume_uL': 40, 'kind': SnapshotKind.WATER}]
    source = {'containers': {'source': {'components': components}}, 'alias': components}
    copied = copy_material_snapshot(source)
    assert copied == deepcopy(source)
    assert copied['alias'] is copied['containers']['source']['components']
    assert copied['alias'] is not components
    copied['alias'][0]['volume_uL'] = 10
    assert components[0]['volume_uL'] == 40
    assert copied['alias'][0]['kind'] is SnapshotKind.WATER


def test_snapshot_keeps_cycles_and_aliases_through_extension_objects():
    source = {'items': []}
    source['items'].append(source)
    source['extension'] = ExtensionValue(source)
    source['tuple'] = (source['items'],)
    copied = copy_material_snapshot(source)
    assert copied is not source
    assert copied['items'][0] is copied
    assert copied['extension'].ledger is copied
    assert copied['tuple'][0] is copied['items']


def test_snapshot_preserves_container_subclasses_and_compound_counter_keys():
    source = {'custom': CustomLedger(value=[1]), 'amounts': Counter({('lot', None): 30})}
    copied = copy_material_snapshot(source)
    assert copied == deepcopy(source)
    assert type(copied['custom']) is CustomLedger
    assert copied['custom']['copied_by_extension'] is True
    assert type(copied['amounts']) is Counter
    assert copied['amounts']['absent'] == 0
    copied['custom']['value'].append(2)
    assert source['custom']['value'] == [1]


def test_snapshot_shared_memo_retains_originals_and_prior_copies():
    source = {'numbers': [1, 2, 3], 'payload': b'data'}
    memo = {}
    copied = copy_material_snapshot(source, memo)
    assert copy_material_snapshot(source, memo) is copied
    assert copy_material_snapshot(source['numbers'], memo) is copied['numbers']
    assert any(value is source for value in memo[id(memo)])
    assert any(value is source['numbers'] for value in memo[id(memo)])
    source['numbers'].append(4)
    assert copied['numbers'] == [1, 2, 3]


def test_snapshot_nested_plain_values_match_deepcopy():
    values = [None, True, 1, 1.5, 2j, 'water', b'bytes', (), set(), frozenset({1})]
    for level in range(5):
        values = [{'level': level, 'values': values}, [values, values]]
        assert copy_material_snapshot(values) == deepcopy(values)
