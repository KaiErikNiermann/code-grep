static DEFINE_MUTEX(file_lock);

int first(int x) {
  static EIGEN_DECLARE_CONST_Packet4f(half, 0.5f);
  static EIGEN_DECLARE_CONST_Packet4f(one, 1.0f);  // trailing comment
  return x;
}

int second(int y) {
  static Foo(z);
  return y;
}

int third(void) { return 3; }
