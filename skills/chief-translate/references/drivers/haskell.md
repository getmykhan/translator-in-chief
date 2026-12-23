# Haskell driver

`chief` calls your Haskell module through one executable, `app/ChiefDriver.hs`, so Haskell works as the destination (`chief verify`). It needs `aeson`, `bytestring`, `containers` and `text`. The pattern is the one in [README.md](README.md). The template is destination-only and has no list mode; a team that wants to record from Haskell adds one as README checklist item 6 describes, using the per-unit listing table in [go.md](go.md).

Set it up:

1. Add `app/ChiefDriver.hs` to your cabal project as an `executable chief-driver` and paste the template below.
2. Change the `Shipping` import to your modules, fill in `fns` (and `classes` for stateful scenarios), and leave the plumbing alone.
3. Configure the language. Haskell has no built-in entry, so declare all four fields:

```json
{"canonical": "haskell", "sources": ["py"],
 "languages": {"haskell": {"ext": [".hs"], "cwd": "hs",
   "build": "cabal build -v0 exe:chief-driver",
   "driver": "\"$(cd {cwd} && cabal list-bin -v0 exe:chief-driver)\" {unit}"}}}
```

The cabal stanza:

```
executable chief-driver
    main-is:          ChiefDriver.hs
    hs-source-dirs:   app, src
    other-modules:    Shipping
    build-depends:    base, aeson, bytestring, containers, text
    default-language: Haskell2010
```

The driver reads one request per line with `isEOF` and `BS.getLine`, decodes with `eitherDecodeStrict`, dispatches on `fn` through a `Map Text ([Value] -> Either Text Value)`, writes each answer with `BL.putStr` and `hFlush stdout`, and writes the `$elapsed_ns` line at EOF. A line that does not parse answers `chief:protocol`, an unknown function `chief:missing:NAME`. The driver keeps a private copy of stdout with `hDuplicate` and points stdout at stderr with `hDuplicateTo`, so a `print` in the code under test cannot corrupt the protocol.

```haskell
{-# LANGUAGE ExistentialQuantification #-}
{-# LANGUAGE OverloadedStrings #-}
-- chief driver (wire protocol v2): lets `chief verify` call this module.
-- Run as `cabal run -v0 chief-driver -- UNIT`. Edit the dispatch table; leave the plumbing alone.
-- Destination only: there is no list mode. To record from Haskell, see README checklist item 6.
-- Answers go to a private copy of stdout; a print in the code under test lands on stderr.
module Main (main) where

import Control.Exception (SomeException, evaluate, try)
import Data.Aeson (Value (..), eitherDecodeStrict, encode, fromJSON, object, toJSON, (.=))
import qualified Data.Aeson as A
import qualified Data.Aeson.KeyMap as KM
import qualified Data.ByteString as BS
import qualified Data.ByteString.Lazy as BL
import Data.IORef (modifyIORef', newIORef, readIORef)
import Data.List (mapAccumL)
import qualified Data.Map.Strict as Map
import Data.Map.Strict (Map)
import Data.Text (Text)
import qualified Data.Text as T
import GHC.Clock (getMonotonicTimeNSec)
import GHC.IO.Handle (hDuplicate, hDuplicateTo)
import System.Environment (getArgs, lookupEnv)
import System.IO (hFlush, isEOF, stderr, stdout)
import Text.Read (readMaybe)

import qualified Shipping -- your modules

-- ---- dispatch table: edit this part ----

-- | One public function: decoded arguments in, the value or the source's error kind (its exception class name) out.
type Call = [Value] -> Either Text Value

-- | The key is the name on the wire: "unit.function", named the way the other side names its functions.
fns :: Map Text Call
fns =
  Map.fromList
    [ ( "shipping.quote_cents"
      , \a -> case a of
          [w, s] -> do
            w' <- int w
            s' <- str s
            fromInt <$> Shipping.quoteCents w' s'
          _ -> bad
      )
    , ( "shipping.parcels"
      , \a -> case a of
          [w, m] -> do
            w' <- int w
            m' <- int m
            toJSON . map fromInt <$> Shipping.parcels w' m'
          _ -> bad
      )
    ]

-- | A class scenario constructs once, then folds its ops over an explicit state: each method takes the
-- state and its arguments and returns the next state with its answer.
data Cls = forall s. Cls ([Value] -> Either Text s) (Map Text (s -> [Value] -> (s, Either Text Value)))

classes :: Map Text Cls
classes = Map.empty

-- ---- plumbing: leave as is ----

bad :: Either Text a
bad = Left "chief:panic"

-- | Python ints are unbounded, so decode into Integer; a {"$int": "..."} tag carries one beyond 2^53-1.
int :: Value -> Either Text Integer
int (Object o)
  | Just (String s) <- KM.lookup "$int" o, Just n <- readMaybe (T.unpack s) = Right n
int v = case fromJSON v of A.Success n -> Right n; A.Error _ -> bad

list :: Value -> Maybe [Value]
list v = case fromJSON v of A.Success xs -> Just xs; A.Error _ -> Nothing

str :: Value -> Either Text Text
str (String s) = Right s
str _ = bad

-- | Integers beyond ±(2^53-1) travel as {"$int": "..."}.
fromInt :: Integer -> Value
fromInt n
  | abs n > 2 ^ (53 :: Int) - 1 = object ["$int" .= show n]
  | otherwise = Number (fromInteger n)

answer :: Either Text Value -> Value
answer (Right v) = object ["ok" .= v]
answer (Left k) = object ["err" .= k]

run :: Text -> Value -> Value
run unit (Object o)
  | Just (String f) <- KM.lookup "fn" o =
      case Map.lookup (unit <> "." <> f) fns of
        Nothing -> answer (Left ("chief:missing:" <> f))
        Just call -> answer (call args)
  | Just (String c) <- KM.lookup "new" o =
      case Map.lookup (unit <> "." <> c) classes of
        Nothing -> answer (Left ("chief:missing:" <> c))
        Just (Cls new methods) -> case new args of
          Left k -> answer (Left k)
          Right st -> answer (Right (toJSON (snd (mapAccumL step st ops))))
          where
            step s op = case op of
              p | Just [String m, xs] <- list p, Just xs' <- list xs -> case Map.lookup m methods of
                Nothing -> (s, answer (Left ("chief:missing:" <> m)))
                Just f -> let (s', r) = f s xs' in (s', answer r)
              _ -> (s, answer bad)
  where
    args = maybe [] id (KM.lookup "args" o >>= list)
    ops = maybe [] id (KM.lookup "ops" o >>= list)
run _ _ = answer (Left "chief:protocol")

main :: IO ()
main = do
  out <- hDuplicate stdout -- the real stdout, kept for answers
  hDuplicateTo stderr stdout -- whatever the code under test prints lands on stderr
  argv <- getArgs
  envUnit <- lookupEnv "CHIEF_UNIT"
  let unit = T.pack (case argv of u : _ -> u; [] -> maybe "" id envUnit)
  elapsed <- newIORef (0 :: Integer)
  let loop = do
        eof <- isEOF
        if eof
          then do
            n <- readIORef elapsed
            BL.hPutStr out (encode (object ["$elapsed_ns" .= n]) <> "\n")
            hFlush out
          else do
            line <- BS.getLine
            if BS.null line
              then loop
              else do
                t0 <- getMonotonicTimeNSec
                let ans = case eitherDecodeStrict line of
                      Left _ -> answer (Left "chief:protocol")
                      Right req -> run unit req
                    bytes = encode ans
                -- force the call inside the handler: a lazy exception becomes chief:panic, not a crash
                r <- try (() <$ evaluate (BL.length bytes)) :: IO (Either SomeException ())
                t1 <- getMonotonicTimeNSec
                modifyIORef' elapsed (+ toInteger (t1 - t0))
                BL.hPutStr out (either (const (encode (answer bad))) (const bytes) r <> "\n")
                hFlush out
                loop
  loop
```

## Fill in the table

- The keys are the names on the wire: `"unit.function"`, named the way the other side names its functions (checklist item 1 in [README.md](README.md)).
- A function returns `Left kind` for the error the source raises. Name the kind like the source's exception class (`QuoteError`).
- Decode arguments with `int` and `str`. A wrong type or a missing argument answers `chief:panic`.
- Wrap a result with `fromInt` for an `Integer`, so one beyond ±(2^53-1) travels as `{"$int": "..."}`.
- A class scenario is a fold over its ops with an explicit state: `Cls new methods`, where each method takes the state and its arguments and returns the next state with its answer.
- A scenario can also start from what a function returns (`fn` with `ops`), and a step `[method, args, n]` calls into what step n returned; that step answers `{"$obj": true}`. A returned object answers its public fields. The template does not do either yet: follow [protocol.md](../protocol.md) when your source records them.
- An exception thrown while the answer is built becomes `chief:panic`; the process keeps going.

## Traps

The first five rows are Haskell's own; the rest the template handles.

| Trap | What to do |
|---|---|
| `quot` and `rem` truncate toward zero; Python's `//` and `%` floor | use `div` and `mod` (and `divMod`) |
| `Int` is 64-bit and wraps; Python ints are unbounded | use `Integer` when the source is Python; the template decodes `$int` into `Integer` |
| `Text` length counts code points, `String` is a list of code points, neither counts grapheme clusters | match what the source counts; Python's `len` counts code points too |
| `round` is banker's rounding | it matches Python's `round`, so port it as is |
| `replicate` with a negative count gives `[]` | it matches `[x] * n` in Python |
| aeson writes `NaN` and `Infinity` as `null`, so a float answer loses its value | return `{"$float": "nan"}`, `{"$float": "inf"}` or `{"$float": "-inf"}` from the handler |
| `Nothing` encodes as `null`; an empty list or `""` stays `[]` or `""`. Python's `None` is `null` and `[]` is `[]` | map `None` to `Nothing` or `Null` and keep the empty values separate; do not use `mempty` for `None` |
| a `print` in the code under test corrupts stdout | the template points stdout at stderr |
| a lazy exception escapes the handler | the driver forces each encoded answer inside `try` |
