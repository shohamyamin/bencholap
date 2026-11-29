import datetime

from bencholap import benchmarks
from bencholap.dataset import _partition_slices, _slice_predicates, _sql_literal


class Q:
    def __init__(self, values):
        self.values = values

    def __call__(self, sql):
        assert sql.startswith("SELECT DISTINCT ss_sold_date_sk FROM (")
        return type("R", (), {"rows": [(v,) for v in self.values]})


def test_few_values_need_no_slices():
    assert _slice_predicates("d", list(range(200)), 200) == []


def test_slices_cover_every_value_once_and_nulls_last():
    values = list(range(10, 0, -1))
    preds = _slice_predicates("d", values, 4)
    assert preds == ["d BETWEEN 1 AND 4", "d BETWEEN 5 AND 8", "d BETWEEN 9 AND 10", "d IS NULL"]


def test_literals():
    assert _sql_literal(datetime.date(2020, 1, 2)) == "DATE '2020-01-02'"
    assert _sql_literal("o'k") == "'o''k'"


def test_only_single_plain_partition_column_is_sliced():
    tl = benchmarks.TableLayout(partitioning=("ss_sold_date_sk",))
    assert len(_partition_slices(Q(range(1800)), "SELECT * FROM t", tl)) == 10
    assert _partition_slices(Q([]), "x", benchmarks.TableLayout(partitioning=("month(d)",))) == []
    assert _partition_slices(Q([]), "x", benchmarks.TableLayout(partitioning=("a", "b"))) == []
    assert _partition_slices(Q([]), "x", benchmarks.TableLayout()) == []
