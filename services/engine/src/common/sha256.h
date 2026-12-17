// SHA-256 (FIPS 180-4), incremental. Used to verify snapshot file checksums and the edge order.
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace ecoroute {

class Sha256 {
 public:
  Sha256();
  void update(const void* data, std::size_t n);
  std::string hex();  // finalizes; the object must not be updated afterwards

 private:
  void block(const std::uint8_t* p);
  std::uint32_t h_[8];
  std::uint8_t buf_[64];
  std::size_t buf_len_ = 0;
  std::uint64_t total_ = 0;
};

std::string sha256_hex(const void* data, std::size_t n);

}  // namespace ecoroute
