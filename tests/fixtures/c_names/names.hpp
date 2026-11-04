template <class T> struct basic_string { void swap(basic_string&); };

template <class T>
void basic_string<T>::
  swap(basic_string& s) {}

#define CONSTEXPR constexpr
CONSTEXPR pair<int, int>
  minmax(int a, int b);
