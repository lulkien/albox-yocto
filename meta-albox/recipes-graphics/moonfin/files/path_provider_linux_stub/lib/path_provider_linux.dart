import 'dart:io';

import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';

class PathProviderLinux extends PathProviderPlatform {
  static void registerWith() {
    PathProviderPlatform.instance = PathProviderLinux();
  }

  String get _base {
    for (final name in const [
      'ALBOX_DATA_DIR',
      'XDG_DATA_HOME',
      'HOME',
    ]) {
      final value = Platform.environment[name];
      if (value != null && value.isNotEmpty) {
        return value;
      }
    }
    return '/mnt/data/appdata/moonfin';
  }

  String _directory(String name) {
    final path = '$_base/$name';
    Directory(path).createSync(recursive: true);
    return path;
  }

  @override
  Future<String?> getTemporaryPath() async {
    final configured = Platform.environment['TMPDIR'];
    if (configured != null && configured.isNotEmpty) {
      Directory(configured).createSync(recursive: true);
      return configured;
    }
    return _directory('tmp');
  }

  @override
  Future<String?> getApplicationSupportPath() async => _directory('support');

  @override
  Future<String?> getApplicationDocumentsPath() async => _directory('documents');

  @override
  Future<String?> getApplicationCachePath() async {
    final configured = Platform.environment['XDG_CACHE_HOME'];
    if (configured != null && configured.isNotEmpty) {
      Directory(configured).createSync(recursive: true);
      return configured;
    }
    return _directory('cache');
  }

  @override
  Future<String?> getDownloadsPath() async => _directory('downloads');
}
