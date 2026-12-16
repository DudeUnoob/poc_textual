import json

import openpyxl
import pandas as pd
import pytest

import compare
from scoring import score


@pytest.mark.parametrize("field", ["Dwelling Number", "House Number", "Family Number",
                                    "Street Number", "Apartment Number", "Estimated Birth Year"])
def test_identifiers_and_other_numbers_never_receive_age_tolerance(field):
    strategy = compare.classify_strategy(field)
    assert strategy == "exact"
    assert compare.field_match("1", 1.0, strategy)
    assert not compare.field_match("001", 1, strategy)
    assert not compare.field_match("123456", "123457", strategy)


def test_classify_strategy_age_still_numeric():
    assert compare.classify_strategy("Age") == "numeric"


def test_classify_strategy_default_fuzzy():
    assert compare.classify_strategy("Occupation") == "fuzzy"


def test_field_match_numeric_accepts_int_vs_float_string():
    # The exact observed failure: extracted "1" vs ground truth "1.0".
    assert compare.field_match("1", "1.0", "numeric") is True


def test_field_match_numeric_rejects_real_mismatch():
    assert compare.field_match("5", "1.0", "numeric") is False


def test_field_match_numeric_within_tolerance():
    assert compare.field_match("3", "2", "numeric") is True


def test_row_field_match_rate_and_row_accuracy_diverge():
    # A row with 13/14 fields matching should pass the 80%-threshold metric
    # but still fail the strict all-fields-must-match row_accuracy metric --
    # the two are meant to coexist, not collapse into one number.
    compare_columns = [f"field_{i}" for i in range(14)]
    row_result = {"line_number": 1, "all_match": True, "fields": {}}
    n_matched = 0
    for i, field in enumerate(compare_columns):
        matched = i != 0  # first field mismatches, rest match
        row_result["fields"][field] = {"match": matched}
        if not matched:
            row_result["all_match"] = False
        else:
            n_matched += 1
    row_result["fields_matched"] = n_matched
    row_result["fields_total"] = len(compare_columns)
    row_result["field_match_rate"] = n_matched / len(compare_columns)

    assert row_result["field_match_rate"] == 13 / 14
    assert row_result["field_match_rate"] >= compare.ROW_ACCURACY_THRESHOLD
    assert row_result["all_match"] is False


def workbook(tmp_path, rows, configure=None):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    if configure:
        configure(book.active)
    path = tmp_path / "test.xlsx"
    book.save(path)
    return path


def test_compare_and_benchmark_union_denominators(tmp_path):
    book = workbook(tmp_path, [["Line Number", "Surname", "Age"], [1, "Example", 45]])
    prediction = tmp_path / "response.json"
    payload = {"records": [{"Line Number": 1, "Age": 45}, {"Line Number": 2, "Age": 73}]}
    prediction.write_text(json.dumps(payload))
    metrics, rows = compare.compare(prediction, book, "Sheet", 1880, 1)
    assert metrics["overall_field_accuracy"] == metrics["exact_accuracy"] == .25
    assert metrics["nonblank_exact_accuracy"] == .5
    assert metrics["row_accuracy"] == metrics["exact_row_accuracy"] == 0
    assert metrics["extra_lines"] == [2] and metrics["missing_fields"] == 1
    assert rows[1]["row_status"] == "extra" and not rows[0]["fields"]["Surname"]["match"]
    assert metrics["row_recall"] == 1 and metrics["row_precision"] == .5


def test_declared_text_tolerances_and_missing_fields_are_distinct():
    truth = [{"Line Number": 1, "Age": 40, "Race": None, "Given Name": "Ada"}]
    prediction = {"records": [{"Line Number": 1, "Age": 41, "Given Name": "ADA"}]}
    metrics, cells = score(prediction, truth, ["Age", "Race", "Given Name"])
    assert metrics["cell_accuracy"] == 2/3 and metrics["exact_accuracy"] == 1/3
    assert metrics["raw_exact_accuracy"] == 0 and metrics["nonblank_exact_accuracy"] == .5
    assert not cells[1]["field_present"] and not cells[1]["normalized_exact_match"]
    metrics, _ = score({"records": truth}, truth, ["Race"])
    assert metrics["nonblank_scored"] == 0 and metrics["nonblank_exact_accuracy"] is None


@pytest.mark.parametrize("fields", [[], ["Age", "age"], ["Line Number"], [""], ["Missing"]])
def test_invalid_scoring_sets_cannot_pass(fields):
    with pytest.raises(ValueError):
        score({"records": []}, [{"Line Number": 1, "Age": 45}], fields)


@pytest.mark.parametrize("line", [False, True, -1, 0, None, "1.5", "I", float("nan")])
def test_invalid_line_keys(line):
    with pytest.raises(ValueError, match="line number"):
        score({"records": [{"Line Number": line}]}, [{"Line Number": 1, "Age": 45}], ["Age"])


@pytest.mark.parametrize("lines", [[1, 1], [1, 2, 3, 2, 3], [1, None, 1], [1, 2, "02"]])
def test_ambiguous_or_reordered_reference_requires_human_alignment(lines):
    with pytest.raises(ValueError):
        compare.split_into_physical_pages(pd.DataFrame({"Line Number": lines}), "Line Number")


def test_verified_block_can_be_recovered_without_shifting_rows():
    frame = pd.DataFrame({"Line Number": [1, 2, 3, 2, 3], "Surname": list("ABCDE")})
    with pytest.raises(ValueError, match="ambiguous"):
        compare.reference_page(frame, 1)
    page, start, total = compare.reference_page(frame, 2, 1880, 4, 2)
    assert start == 3 and total is None and page[0]["Surname"] == "D"
    with pytest.raises(ValueError, match="reordered"):
        compare.reference_page(frame, 1, 1880, 1, 5)
    with pytest.raises(ValueError, match="1860"):
        compare.reference_page(frame, 1, 1860, 1, 3)


def test_mixed_sides_need_range_but_51_is_a_valid_start():
    frame = pd.DataFrame({"Line Number": [1, 50, 51, 52]})
    with pytest.raises(ValueError, match="ambiguous"):
        compare.reference_page(frame, 1, 1910)
    rows, start, _ = compare.reference_page(frame, 2, 1910, 3, 2)
    assert start == 2 and rows[0]["Line Number"] == 51


def test_literal_none_leading_zero_and_fraction_are_not_coerced(tmp_path):
    path = workbook(tmp_path, [["Line Number", "Occupation", "Age", "House Number", "Family Number"],
                               [1, "None", "3/12", "007", 2]],
                    lambda sheet: setattr(sheet["E2"], "number_format", "000"))
    frame = compare.load_ground_truth(path, "Sheet")
    rows, _, _ = compare.reference_page(frame, 1)
    assert list(rows[0].values()) == [1, "None", "3/12", "007", "002"]


@pytest.mark.parametrize("issue", ["formula", "hidden", "merged", "duplicate"])
def test_spreadsheet_layout_issues_block_automatic_scoring(tmp_path, issue):
    def configure(sheet):
        if issue == "formula":
            sheet["B2"] = "=20+25"
        elif issue == "hidden":
            sheet.row_dimensions[2].hidden = True
        elif issue == "merged":
            sheet.merge_cells("B1:C1")
        elif issue == "duplicate":
            sheet["C1"] = "Age"
    path = workbook(tmp_path, [["Line Number", "Age", "Given Name"], [1, 45, "A"]], configure)
    with pytest.raises(ValueError):
        compare.reference_page(compare.load_ground_truth(path, "Sheet"), 1)
