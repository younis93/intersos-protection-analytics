import copy
import pytest
from pydantic import ValidationError
from backend.kobo import KoboSettings, ChartAppearance, QuestionSettings, analyze
from backend.kobo_api import QuestionResult
from backend.test_kobo import sample

def test_optional_chart_title_survives_saved_settings_and_analysis(sample):
    assert ChartAppearance().title == ''
    settings = KoboSettings(questions={'group/needs': QuestionSettings(appearance={'title': 'الاحتياجات الرئيسية'})})
    restored = KoboSettings.model_validate_json(settings.model_dump_json())
    assert restored.questions['group/needs'].appearance.title == 'الاحتياجات الرئيسية'
    result = next(q for q in analyze(sample[0], restored)['questions'] if q['id'] == 'group/needs')
    assert QuestionResult.model_validate(result).appearance.title == 'الاحتياجات الرئيسية'


@pytest.mark.parametrize('labels', ['both', 'hidden'])
def test_appearance_roundtrip_preserves_results_and_settings_version(sample, labels):
    project = copy.deepcopy(sample[0])
    settings = KoboSettings(questions={'group/needs': QuestionSettings(breakdowns=['group/gender'])})
    before = analyze(project, settings)
    settings.questions['group/needs'].appearance = ChartAppearance(metric='percent', labels=labels, labelPosition='outside', zeroPercentLabels='hide', legend='right', fontSize=14, height=560, grid='hide', bars='stack', categoryLabels='rotate', categoryLabelSize=16, categoryLabelLines=2)
    after = analyze(project, settings)
    original = next(q for q in before['questions'] if q['id'] == 'group/needs')
    changed = next(q for q in after['questions'] if q['id'] == 'group/needs')
    assert changed['rows'] == original['rows']
    assert changed['denominator'] == original['denominator']
    assert changed['breakdownDisplay'] == original['breakdownDisplay']
    assert QuestionResult.model_validate(changed).appearance.metric == 'percent'
    assert QuestionResult.model_validate(changed).appearance.zeroPercentLabels == 'hide'
    assert QuestionResult.model_validate(changed).appearance.labelPosition == 'outside'
    assert QuestionResult.model_validate(changed).appearance.categoryLabels == 'rotate'
    assert QuestionResult.model_validate(changed).appearance.categoryLabelSize == 16
    assert KoboSettings.model_validate_json(settings.model_dump_json()).questions['group/needs'].appearance.categoryLabelLines == 2
    assert KoboSettings.model_validate(settings.model_dump()).questions['group/needs'].appearance.height == 560
    assert KoboSettings.model_validate_json(settings.model_dump_json()).questions['group/needs'].appearance.labels == labels
    assert settings.version == 1


def test_legacy_settings_and_result_default_to_automatic():
    assert QuestionSettings().appearance == ChartAppearance()
    assert ChartAppearance().fontFamily == 'Helvetica Neue'
    assert 'valueAxisMaximum' not in ChartAppearance.model_validate({'valueAxisMaximum': 100}).model_dump()
    assert ChartAppearance(labelPosition='auto').labelPosition == 'outside'
    assert ChartAppearance().legendAlign == 'left'
    assert ChartAppearance().barWidth == 'standard'


def test_axis_lines_are_independent_and_preserve_legacy_visibility(sample):
    hidden = ChartAppearance(valueAxis='hide')
    assert (hidden.horizontalAxisLine, hidden.verticalAxisLine) == ('hide', 'hide')
    legacy = ChartAppearance(valueAxisLine='hide', horizontalAxisLine='show')
    assert (legacy.horizontalAxisLine, legacy.verticalAxisLine) == ('show', 'hide')
    settings = KoboSettings(questions={'group/needs': QuestionSettings(appearance={
        'valueAxis': 'hide', 'horizontalAxisLine': 'show', 'verticalAxisLine': 'hide',
        'barWidth': 'custom', 'customBarWidth': 35, 'barSpacing': 'custom', 'customBarSpacing': 65,
    })})
    restored = KoboSettings.model_validate_json(settings.model_dump_json())
    result = next(q for q in analyze(sample[0], restored)['questions'] if q['id'] == 'group/needs')
    appearance = QuestionResult.model_validate(result).appearance
    assert (appearance.valueAxis, appearance.horizontalAxisLine, appearance.verticalAxisLine) == ('hide', 'show', 'hide')
    assert (appearance.barWidth, appearance.customBarWidth) == ('custom', 35)
    assert (appearance.barSpacing, appearance.customBarSpacing) == ('custom', 65)


def test_layout_prefs_survive_settings_and_analysis(sample):
    settings = KoboSettings(questions={'group/needs': QuestionSettings(appearance={
        'legendAlign': 'center', 'barWidth': 'narrow', 'chartWidthMode': 'custom', 'chartWidth': 480, 'answerSpacing': 'compact',
    })})
    restored = KoboSettings.model_validate_json(settings.model_dump_json())
    result = next(q for q in analyze(sample[0], restored)['questions'] if q['id'] == 'group/needs')
    saved = QuestionResult.model_validate(result).appearance
    assert (saved.legendAlign, saved.barWidth) == ('center', 'narrow')
    assert (saved.chartWidthMode, saved.chartWidth, saved.answerSpacing) == ('custom', 480, 'compact')


@pytest.mark.parametrize('width', [359, 1601, 420.5])
def test_invalid_manual_chart_width(width):
    with pytest.raises(ValidationError):
        ChartAppearance(chartWidthMode='custom', chartWidth=width)


def test_custom_height_and_side_legend_alignment_roundtrip():
    appearance = ChartAppearance(customHeight=517, legend='right', legendVerticalAlign='middle')
    assert ChartAppearance.model_validate_json(appearance.model_dump_json()) == appearance
    with pytest.raises(ValidationError):
        ChartAppearance(customHeight=239)


def test_manual_answer_size_roundtrip():
    appearance = ChartAppearance(fontSize=27)
    assert ChartAppearance.model_validate_json(appearance.model_dump_json()).fontSize == 27
    with pytest.raises(ValidationError):
        ChartAppearance(fontSize=37)


@pytest.mark.parametrize('mode', ['compact', 'medium', 'wide', 'extra-wide'])
def test_chart_width_presets_preserve_saved_custom_width(mode):
    settings = QuestionSettings(appearance={'chartWidthMode': mode, 'chartWidth': 517})
    reopened = QuestionSettings.model_validate_json(settings.model_dump_json())
    assert (reopened.appearance.chartWidthMode, reopened.appearance.chartWidth) == (mode, 517)


@pytest.mark.parametrize('spacing', ['roomy', 4.5, 0, 36])
def test_chart_font_and_spacing_survive_saved_settings_and_analysis(sample, spacing):
    settings = KoboSettings(questions={'group/needs': QuestionSettings(appearance={'fontFamily': 'Aptos', 'fontSize': 24, 'titleFont': 'Helvetica Neue', 'titleSpacing': spacing})})
    restored = KoboSettings.model_validate_json(settings.model_dump_json())
    result = next(q for q in analyze(sample[0], restored)['questions'] if q['id'] == 'group/needs')
    appearance = QuestionResult.model_validate(result).appearance
    assert appearance.fontFamily == 'Aptos'
    assert appearance.fontSize == 24
    assert appearance.titleSpacing == spacing
    assert appearance.titleFont == 'Helvetica Neue'


@pytest.mark.parametrize('value', [{'metric':'both'}, {'height':99999}, {'fontSize':-1}, {'legend':'elsewhere'}, {'bars':'normalized'}, {'categoryLabels':'other'}])
def test_invalid_appearance_rejected(value):
    with pytest.raises(ValidationError): QuestionSettings(appearance=value)


@pytest.mark.parametrize(('appearance', 'position'), [({}, 2), ({'labelPosition': 'auto'}, 2), ({'labelPosition': 'inside'}, 3)])
def test_native_labels_follow_series_metric_and_keep_formulas(monkeypatch, appearance, position):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    import backend.kobo_excel as native
    cells = {}
    sheet = Mock(Name='_Kobo chart labels')
    sheet.UsedRange = NS(Row=1, Rows=NS(Count=1))
    sheet.Cells.side_effect = lambda row, column: cells.setdefault((row, column), NS(Formula='', Address=f'R{row}C{column}'))
    monkeypatch.setattr(native, '_support_sheet', lambda *_: sheet)
    monkeypatch.setattr(native, 'native_breakdown_columns', lambda *_: [])
    series = []
    points_by_series = []
    for _ in range(2):
        points = [NS(DataLabel=NS(Formula='', Font=NS()), HasDataLabel=True, Format=NS(Fill=NS(ForeColor=NS(RGB=0x7E4A17)))) for _ in range(2)]
        item = Mock(Values=(10, 0))
        item.Points.side_effect = lambda index=None, points=points: NS(Count=len(points)) if index is None else points[index-1]
        series.append(item); points_by_series.append(points)
    chart = Mock()
    collection = Mock(Count=2, side_effect=lambda index: series[index-1])
    chart.SeriesCollection.side_effect = lambda index=None: collection if index is None else series[index-1]
    result = {'id':'q', 'chart':'bar', 'rows':[{'id':'a'}, {'id':'b'}], 'breakdowns':[], 'colors': {'a': '#174A7E'}, 'appearance':appearance}
    native._chart_labels(Mock(), chart, result, ['count','percent'], {}, KoboSettings())
    written = sheet.Range.return_value.Formula
    assert 'TEXT(SUMIFS' in written[0][0]
    assert '0%' in written[0][1]
    assert ' / ' not in written[0][0]
    assert sheet.Range.call_args.args == ('A6:B7',)
    assert points_by_series[0][0].DataLabel.Formula.startswith("='_Kobo chart labels'!")
    assert points_by_series[0][0].DataLabel.Position == position
    assert points_by_series[0][0].DataLabel.Font.Color == native._rgb('#ffffff' if position == 3 else '#263746')
    assert series[0].DataLabels().Font.Size == 11
    assert series[0].DataLabels().Font.Bold is True
    assert points_by_series[0][1].HasDataLabel is False


def test_native_hidden_labels_stay_hidden():
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    from backend.kobo_excel import _chart_labels
    series = NS(HasDataLabels=True)
    chart = Mock()
    chart.SeriesCollection.side_effect = lambda index=None: NS(Count=1) if index is None else series
    _chart_labels(Mock(), chart, {'appearance':{'labels':'hidden'}}, ['count'], {}, KoboSettings())
    assert series.HasDataLabels is False


def test_deferred_native_labels_reacquire_series_after_slicer_refresh():
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    from backend.kobo_excel import _apply_label_style
    point = NS(HasDataLabel=False, DataLabel=NS(Formula='', Font=NS()))
    fresh = Mock()
    fresh.Points.side_effect = lambda index=None: NS(Count=1) if index is None else point
    chart = Mock()
    collection = Mock(Count=1, side_effect=lambda index: fresh)
    chart.SeriesCollection.side_effect = lambda index=None: collection if index is None else fresh
    _apply_label_style((chart, 1, 1, True, 11, 3, '#ffffff', "='_Kobo chart labels'!$A$5", 8))
    assert point.HasDataLabel
    assert point.DataLabel.Formula == "='_Kobo chart labels'!$A$5"
    assert point.DataLabel.Font.Size == 8
    assert point.DataLabel.Position == 3
    assert fresh.DataLabels().Font.Bold
    # An initially empty slicer intersection can remove the former points.
    _apply_label_style((chart, 1, 2, True, 11, 3, '#ffffff', '=A6', None))
    assert fresh.Points.call_args.args == ()


def test_native_contrast_and_label_fit_use_actual_fill_and_font_size():
    from backend.kobo_excel import _label_ink, _rgb, _label_fits
    assert _label_ink(_rgb('#1683d8')) == '#081827'
    assert _label_ink(_rgb('#ffffff')) == '#081827'
    assert _label_ink(_rgb('#123456')) == '#ffffff'
    assert _label_fits('145', 145, 150, 300, 50, 11, False)
    assert not _label_fits('1234567', 145, 150, 300, 30, 16, False)
    assert not _label_fits('1', 1, 150, 300, 50, 11, True)


def test_hidden_labels_survive_kobo_project_reopen(sample, tmp_path):
    from backend.kobo import ProjectStore
    store = ProjectStore(tmp_path / 'labels.sqlite3')
    saved = store.create('Hidden labels', sample[0], b'form', b'data')
    settings = KoboSettings(questions={'group/needs': QuestionSettings(appearance=ChartAppearance(labels='hidden'))})
    store.save(saved['id'], settings)
    reopened = store.get(saved['id'])
    settings = KoboSettings.model_validate(reopened['settings'])
    assert settings.questions['group/needs'].appearance.labels == 'hidden'
    panel = next(q for q in analyze(reopened, settings)['questions'] if q['id'] == 'group/needs')
    assert panel['appearance']['labels'] == 'hidden'
    assert panel['rows']


def test_advanced_appearance_round_trips_for_question_settings():
    appearance = ChartAppearance(
        barCornerRadius=7, labelPosition='callout', switchAxes=True,
        chartTable={'visible': True, 'values': 'both', 'totals': True, 'density': 'compact', 'limit': 10, 'valueLabel': 'Cases', 'hideValueLabel': True},
    )
    saved = ChartAppearance.model_validate(appearance.model_dump())
    assert saved.barCornerRadius == 7
    assert saved.labelPosition == 'callout'
    assert saved.switchAxes is True
    assert saved.chartTable.model_dump() == {
        'visible': True, 'values': 'both', 'totals': True, 'density': 'compact', 'limit': 10, 'valueLabel': 'Cases', 'hideValueLabel': True,
    }
    assert ChartAppearance().chartTable.visible is False
