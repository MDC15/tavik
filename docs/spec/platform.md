# Platform and multimedia architecture

Platform capabilities are packages and runtime adapters, not language syntax.
The compiler core must not link SDL2/SDL3, GLFW, Vulkan, Metal, Direct3D,
OpenGL, WebGPU, audio libraries or window-system libraries by default.

The proposed API boundary consists of `std::platform::window` (Window,
WindowConfig, WindowEvent, InputEvent, presentation), `std::platform::audio`
(AudioDevice, AudioStream, AudioBuffer) and `std::gpu` (Instance, Device,
Queue, Buffer, Texture, Shader, Pipeline, CommandEncoder) over opaque handles.
A `headless` test adapter is required. SDL3 is the first candidate adapter for
window/input and audio; graphics adapters may target Vulkan, Metal, Direct3D or
WebGPU. Backend availability must be reported per target and validated by CI
before being called supported.

Current status: interface design only. No platform adapter is implemented in
0.2 and no graphics/audio dependency is linked into the compiler or runtime.
