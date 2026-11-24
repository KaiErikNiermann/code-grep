val x : int
val f : int -> int
type t = A | B of int
module M : sig
  val inner : int
end
module type S = sig val v : int end
exception Oops of string
external len : string -> int = "caml_len"
