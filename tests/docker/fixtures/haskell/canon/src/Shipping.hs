{-# LANGUAGE OverloadedStrings #-}
-- | Shipping quotes for the checkout page: a port of py/shipping.py.
module Shipping (quoteCents, parcels) where

import Data.Text (Text)

rate :: Text -> Maybe Integer
rate "standard" = Just 499
rate "express" = Just 1299
rate _ = Nothing

-- | Left carries the source's exception class name.
quoteCents :: Integer -> Text -> Either Text Integer
quoteCents weight speed
  | weight <= 0 = Left "QuoteError"
  | otherwise = case rate speed of
      Nothing -> Left "QuoteError"
      Just r -> Right (r + 85 * max 0 (negate (negate (weight - 1000) `div` 500)))

parcels :: Integer -> Integer -> Either Text [Integer]
parcels weight maxGrams
  | maxGrams <= 0 = Left "QuoteError"
  | otherwise = Right (replicate (fromIntegral full) maxGrams ++ [rest | rest /= 0])
  where
    full = weight `div` maxGrams
    rest = weight `mod` maxGrams
