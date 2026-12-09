#ifndef MOONFIN_VIDEO_PLUGIN_H_
#define MOONFIN_VIDEO_PLUGIN_H_

#include <flutter/plugin_registrar.h>
#include <flutter/texture_registrar.h>

#include <variant>

#include <atomic>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

struct mpv_handle;
struct mpv_render_context;

class MoonfinVideoPlugin : public flutter::Plugin {
 public:
  static void RegisterWithRegistrar(flutter::PluginRegistrar* registrar);
  explicit MoonfinVideoPlugin(flutter::TextureRegistrar* textures);
  ~MoonfinVideoPlugin() override;

  void Pause();
  void Resume();

 private:
  void Open(const std::string& url);
  void RenderFrame();
  const FlutterDesktopPixelBuffer* CopyBuffer(size_t width, size_t height);

  flutter::TextureRegistrar* textures_;
  std::mutex mutex_;
  mpv_handle* mpv_ = nullptr;
  mpv_render_context* render_ = nullptr;
  std::unique_ptr<flutter::TextureVariant> texture_;
  std::vector<uint8_t> pixels_;
  size_t width_ = 0;
  size_t height_ = 0;
  int64_t texture_id_ = -1;
  std::atomic<bool> paused_{false};
};

#endif  // MOONFIN_VIDEO_PLUGIN_H_
