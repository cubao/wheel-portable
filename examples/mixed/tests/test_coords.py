from coords import east, north


def test_steps():
    assert (east(2), north(3)) == (3, 4)
