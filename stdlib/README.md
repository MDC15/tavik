# Tavik standard library status

`stdlib/` is the standard-library source boundary. Tavik 0.1 compiler intrinsics
currently include only the bootstrap scalar `print` operation. `runtime/` is a
small standalone C runtime support library (panic, aligned allocation, UTF-8
byte string views, and byte buffers); it is not yet implicitly linked by the
compiler. The API catalogue in `docs/api/standard-library.md` distinguishes
implemented runtime primitives from planned modules. Unimplemented modules are
not advertised as callable Tavik APIs.
