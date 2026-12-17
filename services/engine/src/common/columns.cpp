#include "common/columns.h"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <fstream>
#include <sstream>

#include "common/sha256.h"

namespace ecoroute {

static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "snapshot columns are little-endian");

MappedFile::MappedFile(const std::string& path) {
  int fd = ::open(path.c_str(), O_RDONLY);
  if (fd < 0) throw SnapshotError("cannot open " + path);
  struct stat st {};
  if (::fstat(fd, &st) != 0) {
    ::close(fd);
    throw SnapshotError("cannot stat " + path);
  }
  size_ = static_cast<std::size_t>(st.st_size);
  if (size_ > 0) {
    data_ = ::mmap(nullptr, size_, PROT_READ, MAP_PRIVATE, fd, 0);
    if (data_ == MAP_FAILED) {
      ::close(fd);
      data_ = nullptr;
      throw SnapshotError("cannot map " + path);
    }
  }
  ::close(fd);
}

MappedFile::~MappedFile() {
  if (data_) ::munmap(data_, size_);
}

ColumnDir::ColumnDir(std::string dir, json index, bool verify)
    : dir_(std::move(dir)), index_(std::move(index)), verify_(verify) {}

std::shared_ptr<MappedFile> ColumnDir::open(const std::string& name, const char* dtype, std::size_t elem,
                                            std::vector<std::size_t>& shape, std::size_t& count) const {
  if (!index_.contains(name)) throw SnapshotError(dir_ + ": missing array " + name);
  const json& info = index_.at(name);
  if (info.at("dtype").get<std::string>() != dtype)
    throw SnapshotError(dir_ + ": " + name + " has dtype " + info.at("dtype").get<std::string>() +
                        ", expected " + dtype);
  shape = info.at("shape").get<std::vector<std::size_t>>();
  count = 1;
  for (auto s : shape) count *= s;
  auto f = std::make_shared<MappedFile>(dir_ + "/" + info.at("file").get<std::string>());
  if (f->size() != count * elem)
    throw SnapshotError(dir_ + ": " + name + " has " + std::to_string(f->size()) + " bytes, expected " +
                        std::to_string(count * elem));
  if (verify_ && sha256_hex(f->data(), f->size()) != info.at("sha256").get<std::string>())
    throw SnapshotError(dir_ + ": checksum mismatch for " + name);
  return f;
}

json read_json_file(const std::string& path) {
  std::ifstream in(path);
  if (!in) throw SnapshotError("cannot read " + path);
  try {
    return json::parse(in);
  } catch (const json::exception& e) {
    throw SnapshotError(path + ": invalid JSON (" + e.what() + ")");
  }
}

}  // namespace ecoroute
