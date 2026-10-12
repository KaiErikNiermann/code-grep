namespace ns {
const std::string &name() { static std::string s; return s; }
std::vector<int> &&moved() { static std::vector<int> v; return std::move(v); }
int *const ptr_const() { return nullptr; }
template <typename T> T *make() { return new T; }
auto trailing() -> int * { return nullptr; }
struct C {
  C &operator=(const C &) = default;
  int *member() { return nullptr; }
  static C &instance() { static C c; return c; }
};
int *C_out_of_class();
}
int *ns::C::*weird = nullptr;
int *outside() { return nullptr; }
struct Header {
  int plain() { return 1; }
  int *ptr() { return nullptr; }
};
class K {
 public:
  void m() {}
};
