"""Tests for session/ask.py — humanized parameter asks (M2.4 group 2)."""
from fleetpy_copilot.session.ask import humanize_asks, render_ask_text, AskItem


def test_humanize_skips_confirmed_and_unknown():
    items = humanize_asks(
        ["sim_env", "random_seed", "not_a_real_param"],
        confirmed={"random_seed": 0},
    )
    names = [i.name for i in items]
    assert "random_seed" not in names      # already confirmed
    assert "not_a_real_param" not in names  # unknown
    assert "sim_env" in names


def test_humanize_dedupes_and_enriches():
    items = humanize_asks(["sim_env", "sim_env"], confirmed={})
    assert len(items) == 1
    it = items[0]
    assert it.label and it.valid_values  # module param -> has enum values
    # a module param's example lists some valid values
    assert it.example and ("ImmediateDecisionsSimulation" in " ".join(it.valid_values))


def test_module_param_example_lists_valid_values():
    items = humanize_asks(["op_module"], confirmed={})
    assert items and items[0].example and "one of:" in items[0].example


def test_render_ask_text_is_readable_and_not_raw_dump():
    items = humanize_asks(["sim_env", "end_time"], confirmed={})
    text = render_ask_text(items)
    assert "•" in text            # bulleted, friendly
    assert "—" not in text        # no em dash (reads less AI-generated)
    # uses the human label, not only the raw name
    assert any(i.label != i.name for i in items)


def test_render_empty():
    assert render_ask_text([]) == ""


def test_example_for_known_friendly_param():
    items = humanize_asks(["end_time"], confirmed={})
    assert items[0].example == "e.g. 7200 (seconds = 2h)"


# --- data/-backed asks (M2.4 + data folder) ------------------------------------

def test_file_backed_field_shows_ondisk_options():
    items = humanize_asks(["network_name"], confirmed={})
    it = items[0]
    assert "example_network" in it.options
    assert it.example and "available:" in it.example  # real files, not a generic hint


def test_rq_file_options_gated_on_demand_and_network():
    # without demand+network -> no options offered
    bare = humanize_asks(["rq_file"], confirmed={})[0]
    assert bare.options == []
    # with both set -> real request files
    ready = humanize_asks(
        ["rq_file"],
        confirmed={"demand_name": "example_demand", "network_name": "example_network"},
    )[0]
    assert "example_100.csv" in ready.options
