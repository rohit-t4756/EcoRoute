import pytest

from ecoroute_energy.profiles import VALIDATION_STATUS, epa_table, load_profile, profile_ids


def test_ids_are_explicit_and_unique():
    ids = profile_ids()
    assert len(ids) == len(set(ids)) == 58
    assert "car_medium_petrol" in ids and "petrol_demo" not in ids
    with pytest.raises(KeyError):
        load_profile("car_medium_rocket")


@pytest.mark.parametrize("pid", profile_ids())
def test_every_parameter_has_a_source(pid):
    p = load_profile(pid)
    assert set(p.params) == set(p.sources)
    assert all(s == "assumption" or s.startswith("epa_testcar:") for s in p.sources.values())
    assert p.validation_status == VALIDATION_STATUS


def test_light_duty_body_parameters_come_from_epa():
    for pid in ("car_small_petrol", "car_medium_bev", "suv_hev", "light_truck_diesel"):
        p = load_profile(pid)
        for k in ("mass_kg", "cda_m2", "crr0"):
            assert p.sources[k].startswith("epa_testcar:")
    assert load_profile("car_medium_bev").sources["mass_kg"] == "epa_testcar:car_medium/bev"
    assert load_profile("city_bus_diesel").sources["mass_kg"] == "assumption"


def test_overrides_are_marked_and_validated():
    p = load_profile("car_medium_petrol", {"mass_kg": 1700})
    assert p.mass_kg == 1700 and p.sources["mass_kg"] == "user override"
    with pytest.raises(ValueError):
        load_profile("car_medium_petrol", {"crr0": 0.5})
    with pytest.raises(KeyError):
        load_profile("car_medium_petrol", {"wings": 2})


def test_epa_table_provenance():
    t = epa_table()
    assert t["files"] and all(len(f["sha256"]) == 64 for f in t["files"])
    for name, entry in t["classes"].items():
        assert entry["all"]["n"] >= 15, name
