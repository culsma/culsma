"""Known and symbolic quantities use the same material decisions (PM #178)."""
from copy import deepcopy
from dataclasses import replace

import pytest

from culsma.driver.stub import StubDriver
from culsma.pipeline.program_registry import MagneticProgramOutput
from culsma.runtime.executor import run
from culsma.runtime.material.component_entries import (
    component_entry_has_quantity, merge_component_entry, merge_entry_provenance,
    validate_component_entry_set,
)
from culsma.runtime.material.scientific_model_adapter import (
    RuntimePartitionComponent, ScientificModelMaterialAdapter,
)
from culsma.runtime.material.separation_fate import (
    ContentPhysicalState, ExplicitContentFate, resolve_separation_operation_contract,
)
from culsma.runtime.material.unknown_quantity import unknown_mass
from culsma.scientific_model import create_default_scientific_model_resolver
from culsma.scientific_model.material import (
    AssociationTarget, AssociationTargetKind, MaterialEffectCoordinator, MaterialRelation, QuantitySnapshot,
)
from test_kernel_runtime import _build_plan_from_source


SETUP = '''
let sample = tube(label = "Sample", capacity = 1mL, load = [
 content(kind = ContentKind.FORMULATION, type = ContentType.BUFFER, code = "STOCK"):100uL
]);
sample.materials.replace({sample.materials[0]: [
 content(kind = ContentKind.BIO_MOLECULE_OR_VIRUS, type = ContentType.PROTEIN, code = "TNF"):AMOUNT,
 content(kind = ContentKind.FORMULATION, type = ContentType.BUFFER, code = "CARRIER"):100uL,
 content(kind = ContentKind.BIO_MOLECULE_OR_VIRUS, type = ContentType.PROTEIN, code = "SUPPORT"):1ug
]});
'''


def separation(relation, fraction=1, support_fraction=1):
    associated = ', associated_with = sample.materials.get("SUPPORT")' if relation in {
        MaterialRelation.BEAD_BOUND, MaterialRelation.MEMBRANE_BOUND, MaterialRelation.CELL_BOUND,
    } else ''
    return f'''
sep(sample = sample,
 program = filtration_program(membrane = MembraneType.CONTAINER_SURFACE, drive = FiltrationDrive.ASPIRATION),
 component_fates = {{
  TNF: {{filtrate: {1-fraction}, retentate: {fraction}}},
  CARRIER: {{filtrate: 100%, retentate: 0%}},
  SUPPORT: {{filtrate: {1-support_fraction}, retentate: {support_fraction}}}
 }},
 transitions = [transition(subject = sample.materials.get("TNF"),
 output = FiltrationProgramOutput.RETENTATE, to = MaterialRelation.{relation.name}{associated})]);
'''


def execute(tail, amount='unknown(dimension = mass)'):
    return run(_build_plan_from_source(SETUP.replace('AMOUNT', amount) + tail), StubDriver())


def live_entries(sample, content='TNF'):
    return [entry for entry in sample['component_entries']
            if entry['content_ref'] == content and component_entry_has_quantity(entry)]


def sample_container(result):
    return next(c for c in result.state.artifacts['material_state']['containers'].values()
                if c['metadata'].get('label') == 'Sample')


@pytest.mark.parametrize('relation', [r for r in MaterialRelation if r != MaterialRelation.UNRESOLVED])
@pytest.mark.parametrize('amount', ['unknown(dimension = mass)', '1ug'])
def test_all_author_relations_use_same_flow(relation, amount):
    result = execute(separation(relation, 0.6), amount)
    assert result.ok, result.diagnostics
    entries = live_entries(sample_container(result))
    retained = next(e for e in entries if e['relationship_source'] == 'author_transition')
    assert retained['relation'] == relation.value
    if relation == MaterialRelation.FREE:
        assert retained['associated_with'] is None
    elif relation in {MaterialRelation.BEAD_BOUND, MaterialRelation.MEMBRANE_BOUND, MaterialRelation.CELL_BOUND}:
        assert retained['association_target_kind'] == 'component_entry'
        assert retained['associated_with'] == 'SUPPORT'
    else:
        assert retained['association_target_kind'] == 'container'
        assert retained['associated_with']
    if amount.startswith('unknown'):
        assert retained['quantity']['value'] is None
        assert sum(retained['quantity']['shares'].values()) == pytest.approx(0.6)
        assert sum(sum(e['quantity']['shares'].values()) for e in entries) == pytest.approx(1)
    else:
        assert retained['quantity']['value'] == pytest.approx(0.0006)


@pytest.mark.parametrize('fraction', [0, 0.4, 1])
def test_quantity_snapshot_scales_known_and_unknown(fraction):
    original = QuantitySnapshot(None, 'mg', {'origin': 1})
    scaled = original.scaled(fraction)
    assert dict(original.shares) == {'origin': 1}
    assert dict(scaled.shares) == ({'origin': fraction} if fraction else {})
    assert scaled.value == (None if fraction else 0)
    assert QuantitySnapshot(10, 'mg').scaled(fraction).value == 10 * fraction
    with pytest.raises(TypeError):
        original.shares['origin'] = 2


@pytest.mark.parametrize('value,unit,shares', [
    (None, 'mg', {}), (None, 'uL', {'o': 1}), (None, 'mg', {'o': -1}),
    (None, 'mg', {'o': float('nan')}), (None, 'mg', {'o': True}), (1, 'mg', {'o': 1}),
])
def test_quantity_snapshot_rejects_invalid_unknown(value, unit, shares):
    with pytest.raises(ValueError):
        QuantitySnapshot(value, unit, shares)


@pytest.mark.parametrize('fraction', [-1, 2, float('nan'), float('inf'), True, '0.5'])
def test_quantity_snapshot_rejects_invalid_fraction(fraction):
    with pytest.raises(ValueError):
        QuantitySnapshot(None, 'mg', {'o': 1}).scaled(fraction)


def test_transition_history_retains_origin_and_each_decision():
    entry = {'provenance': {'provider': 'second'}, 'provenance_history': [{'origin': 'original'}]}
    merge_entry_provenance(entry, {'provenance': {'provider': 'first'}})
    assert entry['provenance_history'] == [
        {'provider': 'second'}, {'origin': 'original'}, {'provider': 'first'}]


def test_empty_entry_accepts_new_relationship_and_preserves_history():
    entries = [{'entry_id': 'old', 'content_ref': 'A', 'amount': 0,
                'quantity': {'dimension': 'mass', 'unit': 'mg', 'value': 0},
                'relation': 'free', 'label': 'previous_output'}]
    incoming = {'entry_id': 'new', 'content_ref': 'A', 'amount': None,
                'quantity': {'dimension': 'mass', 'unit': 'mg', 'value': None,
                             'status': 'unknown', 'cross_axis_projection': False, 'shares': {'o': 1}},
                'relation': 'pellet', 'associated_with': 'tube', 'association_target_kind': 'container'}
    before = deepcopy(incoming)
    assert merge_component_entry(entries, incoming) == 'old'
    assert entries[0] == {**incoming, 'entry_id': 'old'}
    assert incoming == before


@pytest.mark.parametrize('relation,fraction,support_fraction', [
    (MaterialRelation.FREE, 0, 1), (MaterialRelation.CELL_BOUND, 1, 0),
])
def test_rejected_transition_is_atomic(relation, fraction, support_fraction):
    baseline = execute('')
    failed = execute(separation(relation, fraction, support_fraction))
    assert not failed.ok
    assert sample_container(failed) == sample_container(baseline)


def test_surface_capture_then_repeated_washes_uses_provider_and_keeps_unknown_mass():
    tail = separation(MaterialRelation.CONTAINER_SURFACE)
    tail += '''
let waste = tube(label = "Waste", capacity = 1mL);
waste << [sample.contents[0]];
let wash = tube(load = [content(kind = ContentKind.FORMULATION, type = ContentType.BUFFER, code = "WASH"):200uL]);
repeat i in schedule(start = 1, end = 2, step = 1) {
 sample << [wash:100uL];
 sep(sample = sample, program = filtration_program(
  membrane = MembraneType.CONTAINER_SURFACE, drive = FiltrationDrive.ASPIRATION));
 waste << [sample.contents[0]];
}
return sample;
'''
    result = execute(tail)
    assert result.ok, result.diagnostics
    entry = live_entries(sample_container(result))[0]
    assert entry['relation'] == 'container_surface'
    assert sum(entry['quantity']['shares'].values()) == 1
    assert sample_container(result)['volume_uL'] == 0


@pytest.mark.parametrize('relation', [MaterialRelation.FREE, MaterialRelation.PELLET,
                                     MaterialRelation.PRECIPITATE, MaterialRelation.DISRUPTED,
                                     MaterialRelation.BEAD_BOUND, MaterialRelation.MEMBRANE_BOUND,
                                     MaterialRelation.CELL_BOUND])
def test_selected_output_transfer_and_repeated_separation(relation):
    tail = separation(relation)
    tail += '''
let target = tube(label = "Target");
target << [sample.contents[1]];
sep(sample = target, program = centrifuge_program(drive = 300g),
 component_fates = {TNF: {supernatant: 100%, pellet: 0%}, SUPPORT: {supernatant: 100%, pellet: 0%}},
 transitions = [transition(subject = target.materials.get("TNF"),
 output = CentrifugeProgramOutput.SUPERNATANT, to = MaterialRelation.FREE)]);
let final = tube(label = "Final");
final << [target.contents[0]];
return final;
'''
    result = execute(tail)
    assert result.ok, result.diagnostics
    final = next(c for c in result.state.artifacts['material_state']['containers'].values()
                 if c['metadata'].get('label') == 'Final')
    entry = live_entries(final)[0]
    assert entry['relation'] == 'free'
    assert sum(entry['quantity']['shares'].values()) == 1
    lineage = entry.get('provenance_history', [entry.get('provenance')])
    assert any(p.get('source_entry_id') == 'STOCK' for p in lineage)


def test_numeric_mass_request_still_rejects_unknown_quantity():
    result = execute('let target = tube(); target << [sample:1ug];')
    assert not result.ok
    assert 'MAT_QUANTITY_UNKNOWN' in [d.code for d in result.diagnostics]


def test_original_pm178_protocol_and_mass_argument():
    from pathlib import Path
    source = (Path(__file__).parent / 'fixtures/pm178_unknown_binding.culs').read_text()
    result = run(_build_plan_from_source(source), StubDriver())
    assert result.ok and not result.diagnostics
    sample = next(c for c in result.state.artifacts['material_state']['containers'].values()
                  if c['metadata'].get('label') == 'SyntheticSample')
    entry = live_entries(sample)[0]
    assert entry['relation'] == 'container_surface'
    assert entry['quantity']['value'] is None
    assert sum(entry['quantity']['shares'].values()) == 1
    assert sample['volume_uL'] == 0


@pytest.mark.parametrize('shares,removed,expected', [
    ({'a': 1}, {'a': 0.6}, True), ({'a': 1}, {'a': 1.1}, False),
    ({'a': 1}, {'b': 1}, False), ({'a': 0.4, 'b': 0.6}, {'a': 0.4, 'b': 0.6}, True),
])
def test_entry_quantity_covers_checks_origin_shares(shares, removed, expected):
    from culsma.runtime.material.component_entries import entry_quantity_covers
    from culsma.runtime.material.unknown_quantity import unknown_mass
    entry = {'amount': None, 'quantity': {**unknown_mass('a'), 'shares': shares}}
    request = {'amount': None, 'quantity': {**unknown_mass('a'), 'shares': removed}}
    assert entry_quantity_covers(entry, request) is expected


def test_entry_quantity_covers_known_units_and_rejects_mismatched_axes():
    from culsma.runtime.material.component_entries import entry_quantity_covers
    entry = {'amount': 1, 'quantity': {'dimension': 'mass', 'unit': 'mg', 'value': 1}}
    request = {'amount': 500, 'quantity': {'dimension': 'mass', 'unit': 'ug', 'value': 500}}
    assert entry_quantity_covers(entry, request)
    request['amount'] = 1500
    assert not entry_quantity_covers(entry, request)
    request['quantity']['dimension'] = 'volume'
    assert not entry_quantity_covers(entry, request)


@pytest.mark.parametrize('amount', ['1ug', 'unknown(dimension = mass)'])
def test_missing_state_only_rule_has_same_diagnostic_and_is_atomic(amount):
    baseline = execute('', amount)
    result = execute('sep(sample = sample, program = disrupt_program(method = DisruptionMethod.SONICATION));', amount)
    assert not result.ok
    assert result.diagnostics[0].code == 'MAT_SCIENTIFIC_MODEL_UNRESOLVED'
    assert sample_container(result) == sample_container(baseline)


@pytest.mark.parametrize('kind,material_type', [
    ('BIO_MOLECULE_OR_VIRUS', 'PROTEIN'), ('BIO_MOLECULE_OR_VIRUS', 'DNA'),
    ('BIO_MOLECULE_OR_VIRUS', 'RNA'), ('BIO_CELLULAR', 'CELL_LINE'),
])
def test_builtin_rule_selection_has_known_unknown_parity(kind, material_type):
    results = []
    for amount in ('1mg', 'unknown(dimension = mass)'):
        source = SETUP.replace('AMOUNT', amount).replace(
            'kind = ContentKind.BIO_MOLECULE_OR_VIRUS, type = ContentType.PROTEIN',
            f'kind = ContentKind.{kind}, type = ContentType.{material_type}', 1)
        result = run(_build_plan_from_source(source +
            'sep(sample = sample, program = centrifuge_program(drive = 300g));'), StubDriver())
        assert result.ok, result.diagnostics
        results.append(sorted(
            (e['relation'], sum(e['quantity']['shares'].values()) if amount.startswith('unknown')
             else e['quantity']['value']) for e in live_entries(sample_container(result))))
    assert results[0] == results[1]


def test_public_adapter_and_provider_receive_symbolic_quantity():
    from culsma.runtime.material.scientific_model_adapter import (
        RuntimePartitionComponent, ScientificModelMaterialAdapter, ResolvedMaterialEffect,
    )
    from culsma.runtime.material.separation_fate import ContentPhysicalState, resolve_separation_operation_contract
    from culsma.scientific_model.material import SepEffectCoordinator, MATERIAL_SEPARATION_FATE, MATERIAL_STATE_TRANSITION
    from culsma.pipeline.program_registry import CentrifugeProgramOutput
    from culsma.runtime.material.separation import resolved_output_component_entry
    from test_scientific_model_runtime_integration import RuntimeMaterialProvider, _resolver, _sep_step

    class SymbolicMaterialProvider(RuntimeMaterialProvider):
        def resolve(self, request):
            quantity = request.payload.components[0].quantity
            assert quantity.value is None
            assert sum(quantity.shares.values()) == 1
            return super().resolve(request)

    provider = SymbolicMaterialProvider()
    adapter = ScientificModelMaterialAdapter(SepEffectCoordinator(_resolver(provider)))
    result = execute('')
    source = sample_container(result)
    entry = live_entries(source)[0]
    component = RuntimePartitionComponent(
        component_id=entry['entry_id'], content_ref=entry['content_ref'], amount=None,
        explicit_fate=None, quantity=entry['quantity'],
        physical_state=ContentPhysicalState(association='free', accessibility='accessible',
                                           preservation_state='declared', source='test'),
    )
    args = dict(state=result.state.artifacts['material_state'], source=source,
                source_quantities=source['component_quantities'], source_id='sample')
    snapshot = adapter.build_component_snapshot(**args, component=component)
    assert snapshot.quantity.value is None
    assert dict(snapshot.quantity.shares) == entry['quantity']['shares']
    effect = adapter.resolve_separation(**args, components={entry['entry_id']: component},
        operation_contract=resolve_separation_operation_contract(
            _sep_step().args['program'], outputs=tuple(CentrifugeProgramOutput)),
        request_id='unknown-provider', output_ids_by_part={'0': 'supernatant-output', '1': 'pellet-output'})
    assert isinstance(effect, ResolvedMaterialEffect)
    assert provider.calls == [MATERIAL_SEPARATION_FATE, MATERIAL_STATE_TRANSITION]
    assert effect.component_effects[0].outputs[1].next_relation == 'pellet'
    resolved = effect.component_effects[0]
    projected = resolved_output_component_entry(
        resolved, resolved.outputs[1], content_ref=entry['content_ref'],
        source_quantity=entry['quantity'], source_class=None, source_entry=entry,
        output_id='pellet-output')
    assert projected['quantity'] == entry['quantity']
    assert projected['relation'] == 'pellet'
    assert projected['associated_with'] == 'pellet-output'
    assert entry['provenance'] in projected['provenance_history']


def test_legacy_numeric_only_provider_is_not_called_for_new_quantity_contract():
    from dataclasses import replace
    from culsma.scientific_model import CapabilityDescriptor, ModelRequest
    from culsma.scientific_model.material import MATERIAL_CONTRACT_VERSION, MATERIAL_SEPARATION_FATE
    from test_scientific_model_runtime_integration import RuntimeMaterialProvider, _resolver

    class LegacyMaterialProvider(RuntimeMaterialProvider):
        @property
        def descriptor(self):
            descriptor = super().descriptor
            return replace(descriptor, capabilities=tuple(
                CapabilityDescriptor(c.capability, '1.0') for c in descriptor.capabilities))

    provider = LegacyMaterialProvider()
    result = _resolver(provider).resolve(ModelRequest(
        request_id='legacy-provider', capability=MATERIAL_SEPARATION_FATE,
        contract_version=MATERIAL_CONTRACT_VERSION, payload={}))
    assert MATERIAL_CONTRACT_VERSION == '2.0'
    assert result.diagnostics[0].code == 'SCIENTIFIC_MODEL_PROVIDER_UNBOUND'
    assert not provider.calls


@pytest.mark.parametrize('ratio', [0, 0.4, 1])
@pytest.mark.parametrize('quantity', [
    None,
    {'dimension': 'mass', 'unit': 'mg', 'value': 2.0},
    {'dimension': 'mass', 'unit': 'mg', 'value': None, 'status': 'unknown',
     'cross_axis_projection': False, 'shares': {'first': 0.4, 'second': 0.6}},
])
def test_component_portion_and_split_preserve_quantity_relationship_and_isolation(quantity, ratio):
    from culsma.runtime.material.component_entries import scale_component_entry, split_component_entry
    unknown = isinstance(quantity, dict) and quantity.get('status') == 'unknown'
    entry = {'entry_id': 'protein', 'content_ref': 'PROTEIN',
             'amount': None if unknown else 20.0,
             'quantity': deepcopy(quantity), 'relation': 'container_surface',
             'associated_with': 'sample', 'association_target_kind': 'container',
             'provenance': {'source_entry_id': 'original', 'path': ['replace', 'bind']}}
    original = deepcopy(entry)
    portion = scale_component_entry(entry, ratio)
    remaining, moved = split_component_entry(entry, ratio)
    assert portion == moved
    assert portion['relation'] == 'container_surface'
    assert portion['associated_with'] == 'sample'
    assert portion['provenance'] == entry['provenance']
    if unknown:
        shares = portion['quantity'].get('shares', {})
        assert shares == (pytest.approx({'first': 0.4 * ratio, 'second': 0.6 * ratio}) if ratio else {})
        if ratio:
            assert portion['quantity']['value'] is None
        else:
            assert portion['quantity']['value'] == 0
        for origin, share in quantity['shares'].items():
            assert (remaining['quantity'].get('shares', {}).get(origin, 0)
                    + moved['quantity'].get('shares', {}).get(origin, 0)) == pytest.approx(share)
    else:
        assert portion['amount'] == pytest.approx(20 * ratio)
        assert remaining['amount'] + moved['amount'] == pytest.approx(20)
        if quantity is not None:
            assert portion['quantity']['value'] == pytest.approx(2 * ratio)
            assert remaining['quantity']['value'] + moved['quantity']['value'] == pytest.approx(2)
    portion['provenance']['path'].append('portion-only')
    remaining['provenance']['path'].append('remainder-only')
    assert moved['provenance'] == original['provenance']
    assert entry == original


@pytest.mark.parametrize('ratio', [-0.1, 1.1, float('nan'), float('inf')])
def test_component_portion_rejects_invalid_fraction_without_mutation(ratio):
    from culsma.runtime.material.component_entries import scale_component_entry
    entry = {'entry_id': 'protein', 'amount': 1.0}
    with pytest.raises(ValueError, match='portion ratio'):
        scale_component_entry(entry, ratio)
    assert entry == {'entry_id': 'protein', 'amount': 1.0}


def test_component_portion_preserves_small_declared_solute_and_split_rounding():
    from culsma.runtime.material.component_entries import scale_component_entry, split_component_entry
    entry = {'amount': 1e-14, 'quantity': {'dimension': 'mass', 'unit': 'mg',
                                        'value': 1e-14, 'solution_solute': True}}
    portion = scale_component_entry(entry, 0.1)
    assert portion['amount'] > 0 and portion['quantity']['value'] > 0
    remaining, moved = split_component_entry(entry, 0.1)
    assert remaining['amount'] == entry['amount'] - moved['amount']
    assert remaining['quantity']['value'] == entry['quantity']['value'] - moved['quantity']['value']


@pytest.mark.parametrize('amount,quantity,fraction,expected', [
    (2.0, None, 0.4, True),
    (None, {'status': 'unknown', 'dimension': 'mass', 'unit': 'mg', 'value': None,
            'cross_axis_projection': False, 'shares': {'beads': 1.0}}, 0.4, True),
    (None, {'status': 'unknown', 'dimension': 'mass', 'unit': 'mg', 'value': None,
            'cross_axis_projection': False, 'shares': {'beads': 1.0}}, 0.0, False),
    (0.0, None, 1.0, False),
    (2e-12, None, 0.1, False),
    (2e-12, {'unit': 'mg', 'value': 2e-12, 'solution_solute': True}, 0.1, True),
])
def test_magnetic_support_lookup_uses_projected_quantity(amount, quantity, fraction, expected):
    adapter = ScientificModelMaterialAdapter(
        MaterialEffectCoordinator(create_default_scientific_model_resolver()))
    component = RuntimePartitionComponent(
        component_id='beads', content_ref='BEADS', amount=amount, quantity=quantity,
        explicit_fate=None,
        physical_state=ContentPhysicalState(association='free', accessibility='accessible',
                                           preservation_state='declared', source='test'),
    )
    state = {'content_registry': {'BEADS': {'content_attrs': {'bead_property': 'magnetic'}}}}
    assert component.has_output_quantity(fraction) is expected
    component = replace(component, explicit_fate=ExplicitContentFate(
        component_id='beads', ratios=(fraction, 1-fraction), declared_slots=('bound', 'flowthrough')))
    contract = resolve_separation_operation_contract(
        {'name': 'magnetic_program', 'args': []}, outputs=tuple(MagneticProgramOutput))
    snapshot = adapter.build_component_snapshot(
        state=state, source={}, source_quantities={}, component=component, source_id="tube",
    )
    assert component.attributes(state) == {"bead_property": "magnetic"}
    assert component.is_magnetic_support(state)
    fates = adapter.separation.resolve_allocations(
        state=state, components={"beads": component}, snapshots={"beads": snapshot},
        operation=contract, request_id="support",
    )
    assert fates["beads"].allocation.presence_by_role["bound"] is expected
    for target_id in ("beads", "missing"):
        target = AssociationTarget(AssociationTargetKind.COMPONENT_ENTRY, target_id)
        bound = replace(snapshot, relationship=replace(
            snapshot.relationship, relation="bead_bound", association_target=target,
        ))
        facts = adapter.transition.build_transition_context(
            state=state, component=component, snapshot=bound, operation=contract,
            output=contract.outputs[0], fates=fates,
        )
        assert facts["original_support"] == (fates["beads"].allocation if target_id == "beads" else None)
        assert adapter.transition.resolve_output_target(bound, contract.outputs[0], "tube", fates) == target


@pytest.mark.parametrize('relation', ['bead_bound', 'membrane_bound', 'cell_bound'])
@pytest.mark.parametrize('support_amount', [0.0, 1.0, None])
@pytest.mark.parametrize('subject_amount', [1.0, None])
def test_bound_entries_require_live_targets_for_known_and_unknown_quantities(
    relation, support_amount, subject_amount,
):
    subject = {'entry_id': 'subject', 'content_ref': 'TARGET', 'amount': subject_amount,
               'relation': relation, 'associated_with': 'support',
               'association_target_kind': 'component_entry'}
    support = {'entry_id': 'support', 'content_ref': 'SUPPORT', 'amount': support_amount,
               'relation': 'free'}
    for entry in (subject, support):
        if entry['amount'] is None:
            entry['quantity'] = unknown_mass(entry['entry_id'])
    before = deepcopy([subject, support])
    if support_amount == 0:
        with pytest.raises(ValueError, match='references empty component entry'):
            validate_component_entry_set([subject, support], owner='test')
    else:
        validate_component_entry_set([subject, support], owner='test')
    assert [subject, support] == before
