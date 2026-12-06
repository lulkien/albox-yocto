//
// Moonfin SGC runner plugin registrant.
//

#include "generated_plugin_registrant.h"

#include <flutter/plugin_registrar.h>

#include "moonfin_video_plugin.h"

void RegisterPlugins(flutter::PluginRegistry* registry) {
  auto* registrar = flutter::PluginRegistrarManager::GetInstance()
                        ->GetRegistrar<flutter::PluginRegistrar>(
                            registry->GetRegistrarForPlugin("moonfin_video"));
  MoonfinVideoPlugin::RegisterWithRegistrar(registrar);
}
