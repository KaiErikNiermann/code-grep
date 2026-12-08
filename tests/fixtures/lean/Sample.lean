/-
Copyright: a fixture for cg's Lean outline. This comment mentions
def notADeclaration, which is prose, not code.
-/
module

public import Init

/-! # Sample

Module documentation with `theorem inProse` in it. -/

namespace Geometry

/-- A point -- with a doc comment holding a line-comment marker. -/
structure Point where
  x : Nat
  y z : Nat := 0
deriving Repr

inductive Shape where
  /-- A circle. -/
  | circle (r : Nat)
  /-- A square. -/
  | square (side : Nat)

class HasArea (α : Type) where
  area : α → Nat

instance : HasArea Shape where
  area
    | .circle r => 3 * r * r
    | .square s => s * s

@[simp] public meta def Point.origin : Point := ⟨0, 0, 0⟩

@[deprecated Point.origin (since := "2025-10-30")]
public theorem origin_x : Point.origin.x = 0 := rfl

@[to_additive /-- A doc comment
inside an attribute. -/]
def withDocAttribute : Nat := 1

@[deprecated "a string that goes on \
  past its line" (since := "2025-11-29")]
def afterContinuedString (c : Char) : Bool := c == '"'

def area (s : Shape) : Nat := go s
where
  go : Shape → Nat
    | .circle r => r
    | .square s => s

example : 1 = 1 := rfl

mutual
  def isEven : Nat → Bool
    | 0 => true
    | n + 1 => isOdd n
  def isOdd : Nat → Bool
    | 0 => false
    | n + 1 => isEven n
end

section Helpers
  private def helper (n : Nat) : Nat := n + 1
end Helpers

namespace Nested
abbrev Size := Nat
end Nested

end Geometry

class inductive Decision where
  | yes
  | no
