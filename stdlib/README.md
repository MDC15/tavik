# Tavik standard library status

`stdlib/` is the standard-library source boundary. The current executable
standard library is a small set of compiler intrinsics exposed through
`std::io`, `std::string`, and `std::math` imports (standard-library imports are
accepted and stripped/normalized, not linked module files):

- `std::io`: scalar `io::println`/`io::print`/`println` (requires `!{io}`).
- `std::string`: `string::len` (UTF-8 bytes), `string::contains`,
  `string::starts_with`, `string::ends_with`, `string::concat`, plus `Text +`
  concatenation and lexicographic comparisons.
- `std::math`: `math::sqrt`, `math::pow`, `math::floor`, `math::ceil`,
  `math::sin`, `math::cos`, `math::log`, `math::exp` over scalar floats/ints.

Other `std::*` imports are rejected by the frontend with an explicit diagnostic.
Local relative module imports (for example `import geometry` loading a sibling
`geometry.tvk`) are a separate file-based module mechanism with `pub`
visibility; they are not part of the standard library. `runtime/` is a small
standalone C runtime support library (panic, aligned
allocation, UTF-8 byte string views, and byte buffers); it is not yet
implicitly linked by the compiler. The API catalogue in
`docs/api/standard-library.md` distinguishes implemented runtime primitives
from planned modules. Unimplemented modules are not advertised as callable
Tavik APIs.
