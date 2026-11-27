from stand_alloc.generate_data import generate


def test_generator_is_deterministic(tmp_path):
    first = (tmp_path / "s1.csv", tmp_path / "f1.csv")
    second = (tmp_path / "s2.csv", tmp_path / "f2.csv")
    generate(*first)
    generate(*second)
    assert first[0].read_bytes() == second[0].read_bytes()
    assert first[1].read_bytes() == second[1].read_bytes()
