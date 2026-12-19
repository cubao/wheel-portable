#include <pybind11/pybind11.h>

PYBIND11_MODULE(_east, m) {
    m.def("east", [](int x) { return x + 1; });
}
