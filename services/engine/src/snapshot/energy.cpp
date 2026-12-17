#include "snapshot/energy.h"

namespace ecoroute {

std::shared_ptr<const EnergySnapshot> EnergySnapshot::load(const std::string& dir, bool verify) {
  json m = read_json_file(dir + "/manifest.json");
  if (m.value("schema", "") != "ecoroute.energy/1")
    throw SnapshotError(dir + ": unsupported energy schema " + m.value("schema", "?"));
  auto s = std::make_shared<EnergySnapshot>();
  s->dir = dir;
  s->version = m.at("energy_version").get<std::string>();
  const json& g = m.at("graph");
  s->graph_version = g.at("graph_version").get<std::string>();
  s->edge_order_sha256 = g.at("edge_order_sha256").get<std::string>();
  s->turn_order_sha256 = g.at("turn_order_sha256").get<std::string>();
  s->valid_from_utc = m.at("valid_from_utc").get<std::string>();
  s->valid_until_utc = m.at("valid_until_utc").get<std::string>();
  s->weather_fallback = m.at("weather").at("fallback").get<bool>();
  s->weather_source = m.at("weather").value("source", "");
  s->validation_matches = m.at("validation").value("matches", false);
  s->time_sigma_spatial = m.at("time").at("sigma_sys_spatial").get<double>();

  ColumnDir cols(dir, m.at("arrays"), verify);
  s->time_mean = cols.get<float>("edge_time_s_mean");
  s->time_p10 = cols.get<float>("edge_time_s_p10");
  s->time_p90 = cols.get<float>("edge_time_s_p90");
  s->stops_mean = cols.get<float>("edge_stops_mean");
  s->temp_c = cols.get<float>("edge_temp_c");
  s->turn_time_delta = cols.get<float>("turn_time_delta_s");
  s->energy_mean = cols.get<float>("edge_energy_mj_mean");
  s->energy_p10 = cols.get<float>("edge_energy_mj_p10");
  s->energy_p90 = cols.get<float>("edge_energy_mj_p90");
  s->turn_energy_delta = cols.get<float>("turn_energy_delta_mj");
  s->n_edges = s->time_mean.size;
  s->n_turns = s->turn_time_delta.size;

  for (const json& c : m.at("channels")) {
    Channel ch;
    ch.row = c.at("row").get<int>();
    ch.profile = c.at("profile").get<std::string>();
    ch.carrier = c.at("carrier").get<std::string>();
    ch.fuel = c.value("fuel", "");
    ch.boundary = c.value("boundary", "");
    if (!c.at("co2_g_per_mj").is_null()) ch.co2_g_per_mj = c.at("co2_g_per_mj").get<double>();
    ch.co2_note = c.value("co2_note", "");
    ch.sale_unit = c.value("sale_unit", "");
    ch.lhv_mj_per_sale_unit = c.value("lhv_mj_per_sale_unit", 0.0);
    ch.kwh_per_mj = c.value("kwh_per_mj", 1.0 / 3.6);
    if (ch.row != int(s->channels.size())) throw SnapshotError(dir + ": channel rows out of order");
    s->channels.push_back(ch);
  }
  s->n_channels = s->channels.size();
  const json& cold = m.at("cold_start");
  s->cold_start_temps_c = cold.at("temps_c").get<std::vector<double>>();
  for (const auto& [id, p] : m.at("profiles").items()) {
    ProfileInfo pi;
    pi.id = id;
    pi.vehicle_class = p.value("vehicle_class", "");
    pi.powertrain = p.value("powertrain", "");
    pi.kind = p.value("kind", "");
    pi.validation_status = p.at("validation_status").get<std::string>();
    pi.sigma_sys = p.at("sigma_sys").get<double>();
    pi.sigma_sys_source = p.value("sigma_sys_source", "");
    pi.channels = p.at("channels").get<std::vector<int>>();
    pi.co2_available = p.value("co2_available", false);
    pi.charge_sustaining = p.value("charge_sustaining", false);
    if (cold.at("profiles").contains(id)) {
      pi.cold_start_fuel_mj = cold.at("profiles").at(id).at("fuel_mj").get<std::vector<double>>();
      pi.cold_start_source = cold.at("profiles").at(id).value("source", "");
    }
    for (int r : pi.channels)
      if (r < 0 || std::size_t(r) >= s->n_channels) throw SnapshotError(dir + ": profile " + id + " channel row");
    s->profiles.emplace(id, std::move(pi));
  }

  auto shape2 = [&](const Column<float>& c, std::size_t cols_, const char* what) {
    if (c.shape.size() != 2 || c.shape[0] != s->n_channels || c.shape[1] != cols_)
      throw SnapshotError(dir + ": bad shape for " + what);
  };
  shape2(s->energy_mean, s->n_edges, "edge_energy_mj_mean");
  shape2(s->energy_p10, s->n_edges, "edge_energy_mj_p10");
  shape2(s->energy_p90, s->n_edges, "edge_energy_mj_p90");
  shape2(s->turn_energy_delta, s->n_turns, "turn_energy_delta_mj");
  for (const Column<float>* c : {&s->time_p10, &s->time_p90, &s->stops_mean, &s->temp_c})
    if (c->size != s->n_edges) throw SnapshotError(dir + ": inconsistent per-edge array length");
  return s;
}

void EnergySnapshot::check_against(const Graph& g) const {
  if (graph_version != g.version)
    throw SnapshotError("energy snapshot " + version + " is for graph " + graph_version + ", not " + g.version);
  if (edge_order_sha256 != g.edge_order_sha256) throw SnapshotError("energy snapshot edge order differs from the graph");
  if (turn_order_sha256 != g.turn_order_sha256) throw SnapshotError("energy snapshot turn order differs from the graph");
  if (n_edges != g.n_edges || n_turns != g.n_turns) throw SnapshotError("energy snapshot counts differ from the graph");
}

const ProfileInfo& EnergySnapshot::profile(const std::string& id) const {
  auto it = profiles.find(id);
  if (it == profiles.end()) throw std::invalid_argument("unknown profile '" + id + "' in energy snapshot " + version);
  return it->second;
}

}  // namespace ecoroute
