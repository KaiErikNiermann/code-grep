struct A { void* operator new(size_t n); bool operator<(const A&) const; };
void *A::
  operator new(size_t n) { return 0; }
bool A::operator<(const A&) const { return true; }
std::ostream &
operator<<(std::ostream &o, const A &a) { return o; }
