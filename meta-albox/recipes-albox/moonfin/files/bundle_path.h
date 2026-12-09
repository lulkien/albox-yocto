// Resolve a bundle path against the process working directory before passing
// it to FlutterProjectBundle, which otherwise joins relative paths with the
// runner's executable directory.

#ifndef BUNDLE_PATH_
#define BUNDLE_PATH_

#include <climits>
#include <cstdlib>
#include <string>
#include <unistd.h>

inline std::string ResolveBundlePath(const std::string& bundle_path) {
  if (bundle_path.empty()) {
    return bundle_path;
  }

  char resolved[PATH_MAX];
  if (realpath(bundle_path.c_str(), resolved)) {
    return std::string(resolved);
  }

  if (bundle_path[0] == '/') {
    return bundle_path;
  }

  char cwd[PATH_MAX];
  if (!getcwd(cwd, sizeof(cwd))) {
    return bundle_path;
  }
  if (bundle_path == ".") {
    return std::string(cwd);
  }
  return std::string(cwd) + "/" + bundle_path;
}

#endif  // BUNDLE_PATH_
