static int helper(int);
extern int counter;
struct node;

int counter = 0;

struct node {
    int v;
};

static int helper(int x)
{
    return x + 1;
}
