#include <Python.h>

static PyObject ***triple(void) { return NULL; }

const char *const *names(void) { return NULL; }

int (*get_handler(int k))(int) { return NULL; }

static PyObject *
crit(PyObject *self)
{
    Py_BEGIN_CRITICAL_SECTION(self);
    if (self) {
        self = NULL;
    }
    Py_END_CRITICAL_SECTION();
    return self;
}

static PyObject *
threads_semi(PyObject *self)
{
    Py_BEGIN_ALLOW_THREADS;
    if (self) { self = NULL; }
    Py_END_ALLOW_THREADS;
    return self;
}

static void
trash(PyObject *op)
{
    Py_TRASHCAN_BEGIN(op, trash)
    if (op) { op = NULL; }
    Py_TRASHCAN_END
}

static PyObject *
after(PyObject *self) { return self; }
