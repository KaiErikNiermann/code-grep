struct point { int x; };
struct opaque;
typedef struct point point_t;

int point_dist(const struct point *a, const struct point *b);
const char *name_of(struct point p);
char **const *deep(void);
static int (*handler)(int);
int counter;
void done(void) {}
void uses(enum e x, union u y);
void inner(void) { int local(int); }
namespace ns { int in_ns(int); }
int &ref_of(int &x);
class Fwd;
