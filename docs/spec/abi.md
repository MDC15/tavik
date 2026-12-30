# ABI policy

Tavik 0.2 has no stable public ABI. Native output is generated as LLVM IR from
typed MIR and linked by Clang; internal function symbols use the current
`tvk_fn_<name>` convention and structs are passed by value in the backend's
lowered representation. Do not publish binary libraries built with 0.2 as a
stable FFI contract.

The intended ABI requires explicit `extern "C"`, `repr(C)` declarations,
fixed-width integer layouts, pointer-plus-length strings, explicit ownership
transfer, target-specific alignment, panic/error boundary rules, and generated
headers. ABI stability begins only after an RFC and compatibility test suite.
