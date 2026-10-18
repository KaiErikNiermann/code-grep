#include "visitor.h"

// Out-of-line definitions only: the classes are declared in the header.
void Visitor::visitName() {
  int x = 0;
}
void Visitor::visitCall() {}
void Printer::visitCall() {}
void plain() {}
