"""Tests for session/dataprofile.py — cheap metadata profiles of data/ entities.

Exercises the real repo ``data/`` tree (like test_datacatalog.py), plus a
monkeypatched empty root for the never-raises guarantee.
"""
import os

from fleetpy_copilot.session import dataprofile, datacatalog


def test_network_profile_reads_cheap_metadata():
    p = dataprofile.profile("network", "example_network")
    assert p["kind"] == "network"
    assert p["nodes"] > 0 and p["edges"] > 0
    assert p["crs"] == "EPSG:32632"
    assert isinstance(p["has_travel_time_matrix"], bool)


def test_networks_differ_in_size_and_crs():
    a = dataprofile.profile("network", "example_network")
    b = dataprofile.profile("network", "sumo_example")
    # enough to answer "how do they differ?": distinct size and CRS
    assert (a["nodes"], a["edges"], a["crs"]) != (b["nodes"], b["edges"], b["crs"])
    assert b["crs"] == "unknowncrs"


def test_vehicle_profile_is_transposed_spec():
    p = dataprofile.profile("vehicle", "default_vehtype")
    assert p["kind"] == "vehicle"
    assert p["spec"].get("maximum_passengers") == "4"
    assert "range [km]" in p["spec"]


def test_demand_profile_counts_request_files():
    p = dataprofile.profile("demand", "example_demand")
    assert p["kind"] == "demand"
    assert p["request_file_count"] > 0
    assert "example_network" in p["matched_networks"]


def test_unknown_kind_or_name_is_empty_never_raises():
    assert dataprofile.profile("network", "does_not_exist") == {}
    assert dataprofile.profile("bogus_kind", "example_network") == {}
    assert dataprofile.profile("network", "") == {}


def test_missing_data_root_yields_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(datacatalog, "DATA_DIR", str(tmp_path))
    dataprofile.clear_cache()
    try:
        assert dataprofile.profile("network", "example_network") == {}
        assert dataprofile.facts_for_mentions("what is example_network?") == {}
    finally:
        dataprofile.clear_cache()  # drop the empty-root cache for later tests


def test_facts_for_mentions_detects_named_existing_entity():
    facts = dataprofile.facts_for_mentions("what is example_network?")
    assert "network:example_network" in facts
    assert facts["network:example_network"]["nodes"] > 0


def test_facts_for_mentions_empty_when_nothing_named():
    assert dataprofile.facts_for_mentions("make it faster please") == {}


def test_facts_for_mentions_picks_up_confirmed_and_recent():
    # name appears only in current config, not the message
    facts = dataprofile.facts_for_mentions(
        "compare them", confirmed={"network_name": "example_network"}
    )
    assert "network:example_network" in facts
