#ifndef PLAIN_H
#define PLAIN_H

/* A C header that mentions C++ only where code is not:
 * namespace foo { enum class E; } and class Thing : public Base {
 */
static const char *usage = "class object: the base of every type; std::string";

struct point {
	int x;
	int y;
};

#endif
