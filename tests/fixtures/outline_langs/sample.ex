defmodule Greeter do
  @moduledoc "x"
  defstruct [:name]
  def greet(name), do: "hi #{name}"
  defp helper(x) do
    x
  end
  defmacro m(a), do: a
  defmodule Inner do
    def deep, do: 1
  end
end

defprotocol Shape do
  def area(s)
end

defimpl Shape, for: Circle do
  def area(c) when is_map(c), do: 3
end

def loose(x), do: x
