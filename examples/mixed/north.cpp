#include <nanobind/nanobind.h>

NB_MODULE(_north, m) {
    m.def("north", [](int y) { return y + 1; });
}
