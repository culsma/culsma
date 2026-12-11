"""Direct checks of the shared parameter model, independent of execution."""
import pytest

from culsma.common.enum_parameters import EnumParameter, CallParameterContract as LegacyContract
from culsma.common.parameter_contracts import (
    CallParameterContract, ParameterSpec, ReferenceParameter, ReferenceKind,
    TextParameter, ListParameter,
)
from culsma.language.stream.contracts import ObservationUnit, OBSERVATION_UNITS


def test_text_and_list_contracts_keep_open_data_and_validate_declared_items():
    assert TextParameter().validate('label') == 'label'
    assert TextParameter().validate('') == ''
    assert ListParameter(TextParameter()).validate(['CD3', 'CD19']) == ['CD3', 'CD19']
    assert ListParameter(TextParameter()).validate([]) == []
    fields = ['name', {'name': 'reading', 'metadata': [1, None]}]
    assert ListParameter().validate(fields) is fields


@pytest.mark.parametrize('contract,value', [
    (TextParameter(), None), (TextParameter(), 42), (TextParameter(), True),
    (TextParameter(), ObservationUnit.SINGLE_CELL),
    (ListParameter(), None), (ListParameter(), 'CD3'), (ListParameter(), {}),
    (ListParameter(), ('CD3',)),
])
def test_text_and_list_contracts_reject_wrong_shapes(contract, value):
    with pytest.raises(TypeError):
        contract.validate(value)


def test_list_contract_checks_every_item_and_reports_its_position():
    with pytest.raises(ValueError, match='List item 1'):
        ListParameter(TextParameter()).validate(['CD3', 42])


def test_complete_signature_binds_defaults_without_replacing_explicit_empty_values():
    contract = CallParameterContract.from_parameters({
        'sample': ParameterSpec(ReferenceParameter(ReferenceKind.CONTAINER)),
        'unit': ParameterSpec(EnumParameter(ObservationUnit), default=ObservationUnit.SINGLE_CELL),
        'panel': ParameterSpec(ReferenceParameter(ReferenceKind.MARKER_PANEL), required=False),
    })
    assert contract.required_parameters == {'sample'}
    assert contract.bind_arguments({'sample': 'tube'}) == {'sample': 'tube', 'unit': ObservationUnit.SINGLE_CELL}
    assert contract.bind_arguments({'sample': 'tube', 'unit': None})['unit'] is None
    with pytest.raises(ValueError, match='empty'):
        contract.parameters['unit'].validate(None)
    assert ParameterSpec(EnumParameter(ObservationUnit), nullable=True).validate(None) is None
    assert ParameterSpec(OBSERVATION_UNITS).validate('historical_unit') == 'historical_unit'
    assert LegacyContract is CallParameterContract


@pytest.mark.parametrize('arguments, message', [
    ({}, 'Missing required'),
    ({'typo': 'tube'}, 'Unknown'),
    ([('sample', 'a'), ('sample', 'b')], 'Duplicate'),
])
def test_signature_reports_missing_unknown_and_duplicate_arguments(arguments, message):
    contract = CallParameterContract.from_parameters({'sample': ParameterSpec(ReferenceParameter(ReferenceKind.CONTAINER))})
    with pytest.raises(ValueError, match=message):
        contract.bind_arguments(arguments)


def test_incomplete_or_conflicting_parameter_definitions_fail_when_registered():
    with pytest.raises(TypeError):
        ReferenceParameter('container_ref')
    with pytest.raises(TypeError, match='value contract'):
        ParameterSpec(None)
    with pytest.raises(ValueError):
        ParameterSpec(ReferenceParameter(ReferenceKind.CONTAINER), default=10)
    with pytest.raises(TypeError, match='ParameterSpec'):
        CallParameterContract.from_parameters({'x': None})
    with pytest.raises(ValueError, match='derived'):
        CallParameterContract({}, parameters={'unit': ParameterSpec(OBSERVATION_UNITS)})
    legacy = CallParameterContract({'unit': OBSERVATION_UNITS})
    with pytest.raises(ValueError, match='legacy'):
        legacy.bind_arguments({})
    with pytest.raises(ValueError, match='legacy'):
        _ = legacy.required_parameters


@pytest.mark.parametrize('kind,value,expected', [
    (ReferenceKind.CONTAINER, 'tube', 'tube'),
    (ReferenceKind.CONTAINER, {'kind': 'IRIdentifier', 'name': 'tube'}, 'tube'),
    (ReferenceKind.CONTAINER, {'kind': 'container_ref', 'id': 'tube'}, 'tube'),
    (ReferenceKind.MARKER_PANEL, {'kind': 'marker_panel_ref', 'items': ['CD3']},
     {'kind': 'marker_panel_ref', 'items': ['CD3']}),
])
def test_reference_contract_preserves_identity_without_reading_state(kind, value, expected):
    assert ReferenceParameter(kind).validate(value) == expected


@pytest.mark.parametrize('value', [None, 42, True, '', {}, ObservationUnit.SINGLE_CELL,
    {'kind': 'unit_stream_ref', 'id': 'events'}, {'kind': 'container_ref', 'id': ''},
    {'kind': 'IRIdentifier', 'name': ''}, {'kind': 'IRGroup', 'elements': []},
])
def test_container_contract_rejects_noncontainer_values(value):
    with pytest.raises(ValueError):
        ReferenceParameter(ReferenceKind.CONTAINER).validate(value)
