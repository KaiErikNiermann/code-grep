module Demo (greet, Shape(..)) where

import Data.List (sort)

data Shape = Circle Double | Square Double

newtype Name = Name String

type Alias = Int

class Area a where
  area :: a -> Double

instance Area Shape where
  area (Circle r) = r
  area (Square s) = s

greet :: String -> String
greet name = "hi " ++ name

helper x
  | x > 0 = 1
  | otherwise = 0

(<+>) :: Int -> Int -> Int
a <+> b = a + b
answer = 42
(<+>) :: Int -> Int -> Int
a <+> b = a + b
f, g :: Int
f = 1
g = 2
