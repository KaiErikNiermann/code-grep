#!/usr/bin/env bash
plain() { echo a; }
function kw { echo b; }
function kw_paren() { echo c; }
my-dash() { echo d; }
ns::colon() { echo e; }
sub_shell() ( echo f )
outer() {
  inner() { echo g; }
  inner
}
cat <<'DOC'
fake() { not a function; }
DOC
function   spaced   ()   {
  :
}
