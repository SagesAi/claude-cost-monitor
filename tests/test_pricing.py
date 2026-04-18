from cc_monitor.pricing import calc_cost, get_pricing


def test_calc_cost_sonnet_input():
    cost = calc_cost({"input_tokens": 1_000_000, "output_tokens": 0}, model="claude-sonnet")
    assert cost == 3.0


def test_calc_cost_sonnet_output():
    cost = calc_cost({"input_tokens": 0, "output_tokens": 1_000_000}, model="claude-sonnet")
    assert cost == 15.0


def test_calc_cost_opus():
    cost = calc_cost({"input_tokens": 1_000_000, "output_tokens": 0}, model="claude-opus")
    assert cost == 15.0


def test_calc_cost_with_cache():
    cost = calc_cost(
        {
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_read_input_tokens": 1_000_000,
            "cache_creation_input_tokens": 1_000_000,
        },
        model="claude-sonnet",
    )
    expected = 3.0 + 0.3 + 3.75
    assert cost == expected


def test_calc_cost_defaults_to_sonnet_pricing():
    cost = calc_cost({"input_tokens": 1_000_000, "output_tokens": 0}, model="unknown-model")
    assert cost == 3.0
