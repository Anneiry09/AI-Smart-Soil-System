import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';

String _escapeWifiQrField(String value) {
  return value.replaceAllMapped(RegExp(r'[\\,;:]'), (m) => '\\${m[0]}');
}

/// Tạo chuỗi chuẩn Wi-Fi QR (ZXing / Android / iOS):
/// `WIFI:T:WPA;S:<ssid>;P:<password>;;` hoặc `WIFI:T:nopass;S:<ssid>;;`.
String buildWifiQrString(String ssid, String password) {
  final escapedSsid = _escapeWifiQrField(ssid.trim());
  if (password.isEmpty) {
    return 'WIFI:T:nopass;S:$escapedSsid;;';
  }
  final escapedPass = _escapeWifiQrField(password);
  return 'WIFI:T:WPA;S:$escapedSsid;P:$escapedPass;;';
}

class _QrVersionSpec {
  final int version;
  final String eccLevel;
  final int ecIndicator;
  final int dataCodewords;
  final int blocks;
  final int ecPerBlock;

  const _QrVersionSpec(
    this.version,
    this.eccLevel,
    this.ecIndicator,
    this.dataCodewords,
    this.blocks,
    this.ecPerBlock,
  );
}

/// Bộ sinh ma trận QR Code chuẩn ISO/IEC 18004 (Byte mode, Version 1–6, ECC M/L).
/// Thuần Dart, không phụ thuộc gói bên ngoài.
class QrMatrix {
  final int version;
  final int size;
  final String eccLevel;
  final List<List<bool>> modules;

  const QrMatrix({
    required this.version,
    required this.size,
    required this.eccLevel,
    required this.modules,
  });

  bool isDark(int row, int col) => modules[row][col];

  static final Uint8List _gfExp = _initGfExp();
  static final Uint8List _gfLog = _initGfLog(_gfExp);

  static Uint8List _initGfExp() {
    final exp = Uint8List(512);
    int x = 1;
    for (int i = 0; i < 255; i++) {
      exp[i] = x;
      x <<= 1;
      if ((x & 0x100) != 0) x ^= 0x11d;
    }
    for (int i = 255; i < 512; i++) {
      exp[i] = exp[i - 255];
    }
    return exp;
  }

  static Uint8List _initGfLog(Uint8List exp) {
    final log = Uint8List(256);
    for (int i = 0; i < 255; i++) {
      log[exp[i]] = i;
    }
    return log;
  }

  static int _gfMul(int a, int b) {
    if (a == 0 || b == 0) return 0;
    return _gfExp[_gfLog[a] + _gfLog[b]];
  }

  static List<int> _rsGeneratorPoly(int ecLen) {
    List<int> gen = [1];
    for (int i = 0; i < ecLen; i++) {
      final next = List<int>.filled(gen.length + 1, 0);
      for (int j = 0; j < gen.length; j++) {
        next[j] ^= gen[j];
        next[j + 1] ^= _gfMul(gen[j], _gfExp[i]);
      }
      gen = next;
    }
    return gen;
  }

  static List<int> _rsComputeRemainder(List<int> data, int ecLen) {
    final gen = _rsGeneratorPoly(ecLen);
    final rem = List<int>.filled(ecLen, 0);
    for (final byte in data) {
      final factor = byte ^ rem[0];
      for (int j = 0; j < ecLen - 1; j++) {
        rem[j] = rem[j + 1];
      }
      rem[ecLen - 1] = 0;
      if (factor != 0) {
        for (int j = 0; j < ecLen; j++) {
          rem[j] ^= _gfMul(gen[j + 1], factor);
        }
      }
    }
    return rem;
  }

  static const List<_QrVersionSpec> _specsM = [
    _QrVersionSpec(1, 'M', 0, 16, 1, 10),
    _QrVersionSpec(2, 'M', 0, 28, 1, 16),
    _QrVersionSpec(3, 'M', 0, 44, 1, 26),
    _QrVersionSpec(4, 'M', 0, 64, 2, 18),
    _QrVersionSpec(5, 'M', 0, 86, 2, 24),
    _QrVersionSpec(6, 'M', 0, 108, 4, 16),
    _QrVersionSpec(6, 'L', 1, 136, 2, 18),
  ];

  static const List<_QrVersionSpec> _specsL = [
    _QrVersionSpec(1, 'L', 1, 19, 1, 7),
    _QrVersionSpec(2, 'L', 1, 34, 1, 10),
    _QrVersionSpec(3, 'L', 1, 55, 1, 15),
    _QrVersionSpec(4, 'L', 1, 80, 1, 20),
    _QrVersionSpec(5, 'L', 1, 108, 1, 26),
    _QrVersionSpec(6, 'L', 1, 136, 2, 18),
  ];

  static int _computeFormatBits(int ecIndicator, int mask) {
    final data = ((ecIndicator & 0x3) << 3) | (mask & 0x7);
    int rem = data << 10;
    for (int i = 14; i >= 10; i--) {
      if (((rem >> i) & 1) != 0) {
        rem ^= 0x537 << (i - 10);
      }
    }
    return ((data << 10) | rem) ^ 0x5412;
  }

  static bool _maskMatches(int mask, int r, int c) {
    switch (mask) {
      case 0:
        return (r + c) % 2 == 0;
      case 1:
        return r % 2 == 0;
      case 2:
        return c % 3 == 0;
      case 3:
        return (r + c) % 3 == 0;
      case 4:
        return ((r ~/ 2) + (c ~/ 3)) % 2 == 0;
      case 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0;
      case 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0;
      case 7:
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0;
      default:
        return false;
    }
  }

  static void _applyFormatBits(List<List<bool>> matrix, int size, int formatBits) {
    bool bit(int idx) => ((formatBits >> idx) & 1) != 0;
    const topLeftCoords = [
      [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5],
      [8, 7], [8, 8], [7, 8],
      [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
    ];
    for (int i = 0; i < 15; i++) {
      matrix[topLeftCoords[i][0]][topLeftCoords[i][1]] = bit(14 - i);
    }
    for (int i = 0; i < 7; i++) {
      matrix[size - 1 - i][8] = bit(14 - i);
    }
    for (int i = 0; i < 8; i++) {
      matrix[8][size - 8 + i] = bit(7 - i);
    }
  }

  static int _computePenalty(List<List<bool>> matrix, int size) {
    int penalty = 0;

    // Rule 1
    for (int r = 0; r < size; r++) {
      bool runColor = matrix[r][0];
      int runLen = 1;
      for (int c = 1; c < size; c++) {
        if (matrix[r][c] == runColor) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runColor = matrix[r][c];
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }
    for (int c = 0; c < size; c++) {
      bool runColor = matrix[0][c];
      int runLen = 1;
      for (int r = 1; r < size; r++) {
        if (matrix[r][c] == runColor) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runColor = matrix[r][c];
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }

    // Rule 2
    for (int r = 0; r < size - 1; r++) {
      for (int c = 0; c < size - 1; c++) {
        final v = matrix[r][c];
        if (v == matrix[r][c + 1] && v == matrix[r + 1][c] && v == matrix[r + 1][c + 1]) {
          penalty += 3;
        }
      }
    }

    // Rule 3
    int checkLine(List<bool> line) {
      int score = 0;
      for (int i = 0; i <= size - 11; i++) {
        final p1 = line[i] &&
            !line[i + 1] &&
            line[i + 2] &&
            line[i + 3] &&
            line[i + 4] &&
            !line[i + 5] &&
            line[i + 6] &&
            !line[i + 7] &&
            !line[i + 8] &&
            !line[i + 9] &&
            !line[i + 10];
        final p2 = !line[i] &&
            !line[i + 1] &&
            !line[i + 2] &&
            !line[i + 3] &&
            line[i + 4] &&
            !line[i + 5] &&
            line[i + 6] &&
            line[i + 7] &&
            line[i + 8] &&
            !line[i + 9] &&
            line[i + 10];
        if (p1 || p2) score += 40;
      }
      return score;
    }

    for (int r = 0; r < size; r++) {
      penalty += checkLine(matrix[r]);
    }
    for (int c = 0; c < size; c++) {
      final col = List<bool>.generate(size, (r) => matrix[r][c]);
      penalty += checkLine(col);
    }

    // Rule 4
    int dark = 0;
    for (int r = 0; r < size; r++) {
      for (int c = 0; c < size; c++) {
        if (matrix[r][c]) dark++;
      }
    }
    final ratio = (dark * 100.0) / (size * size);
    final k = ((ratio - 50.0).abs() / 5.0).floor();
    penalty += k * 10;

    return penalty;
  }

  factory QrMatrix.encode(String data, {String eccLevel = 'M'}) {
    final bytes = utf8.encode(data);
    final specs = eccLevel.toUpperCase() == 'L' ? _specsL : _specsM;
    _QrVersionSpec? chosen;
    for (final s in specs) {
      if (bytes.length + 2 <= s.dataCodewords) {
        chosen = s;
        break;
      }
    }
    if (chosen == null) {
      throw ArgumentError('Nội dung QR vượt quá dung lượng tối đa 134 byte');
    }

    final size = 17 + 4 * chosen.version;

    // 1. Data bit stream (Byte mode 0100 + 8-bit length + bytes + terminator + pad)
    final bits = <int>[];
    void pushBits(int val, int len) {
      for (int i = len - 1; i >= 0; i--) {
        bits.add((val >> i) & 1);
      }
    }

    pushBits(0x4, 4);
    pushBits(bytes.length, 8);
    for (final b in bytes) {
      pushBits(b, 8);
    }
    final maxDataBits = chosen.dataCodewords * 8;
    final termLen = (maxDataBits - bits.length).clamp(0, 4);
    for (int i = 0; i < termLen; i++) {
      bits.add(0);
    }
    while (bits.length % 8 != 0) {
      bits.add(0);
    }

    final codewords = <int>[];
    for (int i = 0; i < bits.length; i += 8) {
      int b = 0;
      for (int j = 0; j < 8; j++) {
        b = (b << 1) | bits[i + j];
      }
      codewords.add(b);
    }
    const padBytes = [0xec, 0x11];
    int padIdx = 0;
    while (codewords.length < chosen.dataCodewords) {
      codewords.add(padBytes[padIdx & 1]);
      padIdx++;
    }

    // 2. Reed-Solomon ECC & interleaving
    final blockDataLen = chosen.dataCodewords ~/ chosen.blocks;
    final dataBlocks = <List<int>>[];
    final ecBlocks = <List<int>>[];
    for (int b = 0; b < chosen.blocks; b++) {
      final slice = codewords.sublist(b * blockDataLen, (b + 1) * blockDataLen);
      dataBlocks.add(slice);
      ecBlocks.add(_rsComputeRemainder(slice, chosen.ecPerBlock));
    }

    final finalBytes = <int>[];
    for (int i = 0; i < blockDataLen; i++) {
      for (int b = 0; b < chosen.blocks; b++) {
        finalBytes.add(dataBlocks[b][i]);
      }
    }
    for (int i = 0; i < chosen.ecPerBlock; i++) {
      for (int b = 0; b < chosen.blocks; b++) {
        finalBytes.add(ecBlocks[b][i]);
      }
    }

    // 3. Function patterns
    final base = List.generate(size, (_) => List<bool>.filled(size, false));
    final isFunc = List.generate(size, (_) => List<bool>.filled(size, false));

    void setFunc(int r, int c, bool dark) {
      if (r < 0 || r >= size || c < 0 || c >= size) return;
      base[r][c] = dark;
      isFunc[r][c] = true;
    }

    void drawFinder(int top, int left) {
      for (int dr = -1; dr <= 7; dr++) {
        for (int dc = -1; dc <= 7; dc++) {
          final r = top + dr;
          final c = left + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          final isOuter = dr == 0 || dr == 6 || dc == 0 || dc == 6;
          final isInner = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          final inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          setFunc(r, c, inBox && (isOuter || isInner));
        }
      }
    }

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    if (chosen.version >= 2) {
      final center = size - 7;
      for (int dr = -2; dr <= 2; dr++) {
        for (int dc = -2; dc <= 2; dc++) {
          final dist = dr.abs() > dc.abs() ? dr.abs() : dc.abs();
          setFunc(center + dr, center + dc, dist == 2 || dist == 0);
        }
      }
    }

    for (int i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 == 0);
      setFunc(i, 6, i % 2 == 0);
    }

    for (int i = 0; i <= 8; i++) {
      if (i != 6) {
        setFunc(8, i, false);
        setFunc(i, 8, false);
      }
    }
    for (int i = size - 8; i < size; i++) {
      setFunc(8, i, false);
      setFunc(i, 8, false);
    }
    setFunc(size - 8, 8, true);

    // 4. Data placement zig-zag
    final finalBits = <bool>[];
    for (final byte in finalBytes) {
      for (int b = 7; b >= 0; b--) {
        finalBits.add(((byte >> b) & 1) != 0);
      }
    }

    int bitIdx = 0;
    bool upward = true;
    for (int right = size - 1; right >= 1; right -= 2) {
      if (right == 6) right = 5;
      for (int step = 0; step < size; step++) {
        final r = upward ? size - 1 - step : step;
        for (int offset = 0; offset < 2; offset++) {
          final c = right - offset;
          if (!isFunc[r][c]) {
            base[r][c] = bitIdx < finalBits.length ? finalBits[bitIdx] : false;
            bitIdx++;
          }
        }
      }
      upward = !upward;
    }

    // 5. Evaluate all 8 masks
    List<List<bool>>? bestMatrix;
    int bestPenalty = 1 << 30;
    for (int mask = 0; mask < 8; mask++) {
      final candidate = List.generate(size, (r) => List<bool>.from(base[r]));
      for (int r = 0; r < size; r++) {
        for (int c = 0; c < size; c++) {
          if (!isFunc[r][c] && _maskMatches(mask, r, c)) {
            candidate[r][c] = !candidate[r][c];
          }
        }
      }
      _applyFormatBits(candidate, size, _computeFormatBits(chosen.ecIndicator, mask));
      final p = _computePenalty(candidate, size);
      if (p < bestPenalty) {
        bestPenalty = p;
        bestMatrix = candidate;
      }
    }

    return QrMatrix(
      version: chosen.version,
      size: size,
      eccLevel: chosen.eccLevel,
      modules: bestMatrix!,
    );
  }
}

class QrCodeView extends StatelessWidget {
  final String data;
  final double size;
  final Color foregroundColor;
  final Color backgroundColor;

  const QrCodeView({
    super.key,
    required this.data,
    this.size = 196,
    this.foregroundColor = const Color(0xFF13221C),
    this.backgroundColor = Colors.white,
  });

  @override
  Widget build(BuildContext context) {
    QrMatrix? matrix;
    try {
      matrix = QrMatrix.encode(data);
    } catch (_) {
      matrix = null;
    }

    if (matrix == null) {
      return Container(
        width: size,
        height: size,
        alignment: Alignment.center,
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: backgroundColor,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: const Color(0xFFDCE5E0)),
        ),
        child: const Text(
          'Chuỗi QR quá dài',
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
            color: Color(0xFF991B1B),
          ),
        ),
      );
    }

    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        color: backgroundColor,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFDCE5E0)),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(11),
        child: CustomPaint(
          size: Size.square(size),
          painter: _QrCodePainter(
            matrix: matrix,
            foregroundColor: foregroundColor,
            backgroundColor: backgroundColor,
          ),
        ),
      ),
    );
  }
}

class _QrCodePainter extends CustomPainter {
  final QrMatrix matrix;
  final Color foregroundColor;
  final Color backgroundColor;

  const _QrCodePainter({
    required this.matrix,
    required this.foregroundColor,
    required this.backgroundColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    const int quiet = 4;
    final int total = matrix.size + quiet * 2;
    final double cell = size.width / total;

    final bgPaint = Paint()..color = backgroundColor;
    canvas.drawRect(Offset.zero & size, bgPaint);

    final fgPaint = Paint()
      ..color = foregroundColor
      ..style = PaintingStyle.fill;

    for (int r = 0; r < matrix.size; r++) {
      for (int c = 0; c < matrix.size; c++) {
        if (matrix.isDark(r, c)) {
          canvas.drawRect(
            Rect.fromLTWH(
              (c + quiet) * cell,
              (r + quiet) * cell,
              cell + 0.15,
              cell + 0.15,
            ),
            fgPaint,
          );
        }
      }
    }
  }

  @override
  bool shouldRepaint(covariant _QrCodePainter oldDelegate) {
    return oldDelegate.matrix != matrix ||
        oldDelegate.foregroundColor != foregroundColor ||
        oldDelegate.backgroundColor != backgroundColor;
  }
}
