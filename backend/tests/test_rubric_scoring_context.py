"""The evaluator must be able to give full credit on every criterion (#576)."""
from copy import deepcopy
from fractions import Fraction
import json

import pytest

from lamb.evaluaitor.rubric_service import (
    generate_rubric_evaluation_json,
    generate_rubric_evaluation_markdown,
)


def criterion(name, weight, scores):
    return {'name': name, 'weight': weight, 'levels': [
        {'score': s, 'label': f'{name}-{s}', 'description': 'Example'} for s in scores
    ]}


def scoring(criteria, maximum=10):
    data = {'title': 'Lab 3', 'criteria': criteria, 'maxScore': maximum}
    original = deepcopy(data)
    text = generate_rubric_evaluation_markdown(data)
    context = json.loads(generate_rubric_evaluation_json(data))
    assert data == context['rubric'] == original
    system = context['evaluation_instructions']['scoring_system']
    assert 'scaling_factor' not in system['formula']
    assert system['formula']['formula'] in text
    assert '1.67' not in text
    rows = system['criterion_points']
    assert len(rows) == len(criteria)
    points = {}
    for row, item in zip(rows, criteria):
        name = item['name']
        assert row['name'] == name
        assert row['maximum'] == max(level['score'] for level in item['levels'])
        assert len(row['levels']) == len(item['levels'])
        points[name] = {}
        for level in row['levels']:
            score, weighted = level['score'], level['points']
            assert f'| {score} | {weighted} | {name}-{score} | Example |' in text
            points[name][score] = Fraction(weighted)
    return points


@pytest.mark.parametrize('reverse', [False, True])
def test_command_output_and_explanation_are_scored_on_their_own_scales(reverse):
    criteria = [criterion('Evidence', 60, [3, 0, 6]), criterion('Explanation', 40, [0, 2, 4])]
    points = scoring(criteria[::-1] if reverse else criteria)
    evidence, explanation = points['Evidence'], points['Explanation']
    assert evidence[6] + explanation[4] == 10
    assert evidence[3] + explanation[0] == 3
    assert evidence[0] + explanation[0] == 0
    assert evidence[0] + explanation[4] == 4


def test_equal_level_scales_still_use_their_own_weights_and_the_rubric_total():
    points = scoring([criterion('A', 37.5, [4, 2, 1]), criterion('B', 62.5, [4, 0])], 100)
    assert points['A'] == {4: 37.5, 2: 18.75, 1: 9.375}
    assert points['B'] == {4: 62.5, 0: 0}


def test_thirds_and_decimal_weights_are_not_rounded_before_adding():
    thirds = scoring([criterion('A', 100, [3, 1, 0])])
    assert thirds['A'][1] == Fraction(10, 3)
    assert thirds['A'][3] == 10
    points = scoring([criterion('A', 33.3, [0.5, 0.25]), criterion('B', 66.7, [1])], 20)
    assert points['A'][0.25] == Fraction('3.33')
    assert points['A'][0.5] + points['B'][1] == 20


def test_zero_weight_and_a_zero_only_scale_do_not_divide_by_zero():
    points = scoring([criterion('Note', 0, [0]), criterion('A', 100, [0, 5])])
    assert points['Note'][0] == 0
    assert points['A'][5] == 10
