// Column files of the graph and energy snapshots: `<name>.bin`, little-endian, no header; dtype,
// shape and sha256 in the directory's JSON index ("arrays"). Files are memory-mapped read-only.
#pragma once
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "common/json.h"

namespace ecoroute {

struct SnapshotError : std::runtime_error {
  using std::runtime_error::runtime_error;
};

class MappedFile {
 public:
  explicit MappedFile(const std::string& path);
  ~MappedFile();
  MappedFile(const MappedFile&) = delete;
  MappedFile& operator=(const MappedFile&) = delete;
  const void* data() const { return data_; }
  std::size_t size() const { return size_; }

 private:
  void* data_ = nullptr;
  std::size_t size_ = 0;
};

// A typed read-only view of a column; keeps its file mapped.
template <class T>
struct Column {
  const T* data = nullptr;
  std::size_t size = 0;
  std::vector<std::size_t> shape;
  std::shared_ptr<MappedFile> file;
  const T& operator[](std::size_t i) const { return data[i]; }
  // row r of a 2-D column (C order)
  const T* row(std::size_t r) const { return data + r * shape.at(1); }
};

template <class T> const char* dtype_of();
template <> inline const char* dtype_of<float>() { return "<f4"; }
template <> inline const char* dtype_of<double>() { return "<f8"; }
template <> inline const char* dtype_of<std::int32_t>() { return "<i4"; }
template <> inline const char* dtype_of<std::int64_t>() { return "<i8"; }
template <> inline const char* dtype_of<std::uint8_t>() { return "|u1"; }

class ColumnDir {
 public:
  // `index` = the "arrays" object of metadata.json / manifest.json
  ColumnDir(std::string dir, json index, bool verify);
  bool has(const std::string& name) const { return index_.contains(name); }
  template <class T>
  Column<T> get(const std::string& name) const;
  const std::string& dir() const { return dir_; }

 private:
  std::shared_ptr<MappedFile> open(const std::string& name, const char* dtype, std::size_t elem,
                                   std::vector<std::size_t>& shape, std::size_t& count) const;
  std::string dir_;
  json index_;
  bool verify_;
};

template <class T>
Column<T> ColumnDir::get(const std::string& name) const {
  static_assert(sizeof(float) == 4 && sizeof(double) == 8, "IEEE floats required");
  Column<T> c;
  c.file = open(name, dtype_of<T>(), sizeof(T), c.shape, c.size);
  c.data = static_cast<const T*>(c.file->data());
  return c;
}

json read_json_file(const std::string& path);

}  // namespace ecoroute
