# RFC 0001: Native-first backend and platform separation

Status: accepted project baseline for 0.x.

- Default execution model: ahead-of-time native compilation.
- Backend implementation: Clang/LLVM; source-language semantics are not defined
  by C or LLVM behavior.
- Bytecode VM: optional future engine; not required by core programs.
- Runtime: small, explicit and selectively linked.
- SDL2/GLFW/Vulkan/Metal/Direct3D/WebGPU: optional external packages/adapters.
- License: Apache-2.0 for new Tavik work; vendored bootstrap under its original MIT.

Rationale: native-first builds optimize for application, systems and game
workloads without coupling the language specification to multimedia vendors.
The transitional C bridge shortens time-to-first-native-binary but must be
replaced by direct IR before 1.0.
