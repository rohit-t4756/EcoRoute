import pytest

from ecoroute_energy.constants import G, LB_KG, LBF_N, MPH_MS
from ecoroute_energy.tools import epa_testcar as E


def test_coastdown_conversion():
    r = E.coastdown_to_physics(30.0, 0.2, 0.02, 3500)
    m = 3500 * LB_KG
    assert r["mass_kg"] == pytest.approx(m)
    assert r["crr0"] == pytest.approx(30 * LBF_N / (m * G))
    assert r["crr1_s_per_m"] == pytest.approx(0.2 * LBF_N / MPH_MS / (m * G))
    assert r["cda_m2"] == pytest.approx(2 * 0.02 * LBF_N / MPH_MS**2 / E.RHO_REF)
    assert 1.15 < E.RHO_REF < 1.18


def test_class_rules_and_groups():
    assert E.vehicle_class("Car", 3000) == "car_small"
    assert E.vehicle_class("Both", 4000) == "car_medium"
    assert E.vehicle_class("Car", 5000) == "car_large"
    assert E.vehicle_class("Truck", 5000) == "suv"
    assert E.vehicle_class("Truck", 6500) == "light_truck"
    assert E.powertrain_group("Electricity") == "bev"
    assert E.powertrain_group("Federal Cert Diesel 7-15 PPM Sulfur") == "ice_diesel"
    assert E.powertrain_group("Cold CO Regular (Tier 2)") == "ice_gasoline"
    assert E.powertrain_group("Hydrogen 5") is None


def test_derive_on_a_synthetic_workbook(tmp_path):
    """SYNTHETIC workbook in the EPA column layout (not real vehicles)."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    cols = list(E.COLS.values())
    ws.append(cols)
    for i in range(20):
        row = {"Model Year": 2025, "Represented Test Veh Make": "Synth", "Represented Test Veh Model": f"M{i}",
               "Test Vehicle ID": f"V{i}", "Vehicle Type": "Car", "Equivalent Test Weight (lbs.)": 3000,
               "Rated Horsepower": 150, "Test Fuel Type Description": "Tier 2 Cert Gasoline",
               "Police - Emergency Vehicle?": "N", "Target Coef A (lbf)": 25 + i, "Target Coef B (lbf/mph)": 0.1,
               "Target Coef C (lbf/mph**2)": 0.02}
        ws.append([row[c] for c in cols])
        ws.append([row[c] for c in cols])  # duplicate test row: deduplicated
    path = tmp_path / "synthetic.xlsx"
    wb.save(path)
    out = E.derive([path])
    small = out["classes"]["car_small"]
    assert small["all"]["n"] == 20 and "ice_gasoline" in small
    assert small["all"]["crr0"]["median"] == pytest.approx(E.coastdown_to_physics(34.5, 0.1, 0.02, 3000)["crr0"])
    assert out["files"][0]["name"] == "synthetic.xlsx"
