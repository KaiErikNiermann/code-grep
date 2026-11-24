namespace ns {
int twice(int);
}

int free_fn(double);

int free_fn(double d) {
    return (int)d;
}

namespace ns {
int twice(int x) {
    return 2 * x;
}
}
