open Printf
let x = 1
let rec f a = g a and g b = f b
let (+++) a b = a + b
let () = print_endline "hi"
let _ = 3
let (p, q) = (1, 2)
type t = A | B of int
and r = { name : string; mutable n : int }
type 'a box = 'a list
exception Oops of string
external len : string -> int = "caml_len"
module M = struct
  let inner = 2
  type u = int
  module N = struct let deep = 3 end
end
module type S = sig
  val v : int
  type w
end
module F (X : S) : S = struct let v = X.v type w = int end
module A = Map.Make(String)
class point x = object
  val mutable px = x
  method get = px
end
let%test name = true
