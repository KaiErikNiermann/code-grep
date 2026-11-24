package demo

object Greeter {
  val prefix = "hi"
  def greet(name: String): String = s"$prefix $name"
  private def helper(): Unit = ()
}

class Point(x: Int) extends Shape {
  def area: Int = 0
  override def toString = "p"
}

trait Shape {
  def area: Int
}

case class Circle(r: Double)
enum Color { case Red, Green }
type Alias = Int
def topLevel(x: Int): Int = x
val answer = 42

object Indented:
  def body(): Int = 1
  given ord: Ordering[Int] = Ordering.Int
