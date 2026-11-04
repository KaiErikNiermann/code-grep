typedef struct point { int x; } point_t;
typedef struct { int y; int z; } anon_t;
typedef int (*cmp_fn)(const void *, size_t n);
typedef enum { RED, GREEN } color_t;
typedef unsigned long ulong_t;
typedef struct point point_ref_t, *point_ptr;
typedef char name_t[16];
struct node { int v; } head;
static int (*handler)(int);
int (*table[4])(size_t);
int (*with_init)(int) = 0;
int (*get_handler(int k))(int);
void f(void) { typedef int local_t; int (*local_fp)(int); }
