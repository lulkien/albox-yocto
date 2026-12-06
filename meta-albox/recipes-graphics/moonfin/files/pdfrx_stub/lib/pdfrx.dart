import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

class PdfOutlineDest {
  final int pageNumber;

  const PdfOutlineDest(this.pageNumber);
}

class PdfOutlineNode {
  final String title;
  final int page;
  final List<PdfOutlineNode> children;

  PdfOutlineNode({required this.title, required this.page, this.children = const []});

  PdfOutlineDest get dest => PdfOutlineDest(page);
}

class PdfViewerController {
  int get pageCount => 0;

  Future<void> goToPage({required int pageNumber}) async {}

  void zoomUp() {}

  void zoomDown() {}
}

class PdfTextSearcher extends Listenable {
  PdfTextSearcher(PdfViewerController controller);

  final ValueNotifier<int> _notifier = ValueNotifier<int>(0);

  @override
  void addListener(VoidCallback listener) => _notifier.addListener(listener);

  @override
  void removeListener(VoidCallback listener) => _notifier.removeListener(listener);

  void dispose() => _notifier.dispose();

  void search(String pattern) {}

  void resetTextSearch() {}

  Future<void> startTextSearch(String pattern, {bool caseInsensitive = false}) async {}

  Future<void> goToNextMatch() async {}

  Future<void> goToPrevMatch() async {}

  List<dynamic> get matches => const [];

  int? get currentIndex => null;

  void pageTextMatchPaintCallback(canvas, pageRect, page) {}
}

class PdfViewerParams {
  PdfViewerParams({
    this.pagePaintCallbacks = const [],
    this.onViewerReady,
    this.onPageChanged,
  });

  final List<dynamic> pagePaintCallbacks;
  final Future<void> Function(dynamic document, PdfViewerController controller)? onViewerReady;
  final void Function(int? pageNumber)? onPageChanged;
}

class PdfViewer extends StatelessWidget {
  const PdfViewer.data(
    this.bytes, {
    super.key,
    required this.sourceName,
    required this.controller,
    required this.params,
  });

  final Uint8List bytes;
  final String sourceName;
  final PdfViewerController controller;
  final PdfViewerParams params;

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}
