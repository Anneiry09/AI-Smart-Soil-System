import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

/// Danh sách 6 màu avatar preset đồng nhất với hệ màu nông nghiệp của ứng dụng.
const List<String> kAvatarPresetHexColors = <String>[
  '#157347',
  '#0F766E',
  '#1D4ED8',
  '#B45309',
  '#7C3AED',
  '#475569',
];

String userInitials(String fullName) {
  final cleaned = fullName.trim();
  if (cleaned.isEmpty) return 'ND';
  final parts = cleaned.split(RegExp(r'\s+')).where((e) => e.isNotEmpty).toList();
  if (parts.length == 1) {
    final w = parts.first;
    return (w.length >= 2 ? w.substring(0, 2) : w).toUpperCase();
  }
  return '${parts.first[0]}${parts.last[0]}'.toUpperCase();
}

Color? parseAvatarPresetColor(String? avatarData) {
  if (avatarData == null || !avatarData.startsWith('preset:#')) return null;
  final hex = avatarData.substring(8);
  if (hex.length != 6) return null;
  final parsed = int.tryParse('FF$hex', radix: 16);
  return parsed != null ? Color(parsed) : null;
}

Uint8List? decodeAvatarImageBytes(String? avatarData) {
  if (avatarData == null || !avatarData.startsWith('data:image/')) return null;
  final comma = avatarData.indexOf(',');
  if (comma <= 0 || comma + 1 >= avatarData.length) return null;
  try {
    return base64Decode(avatarData.substring(comma + 1));
  } catch (_) {
    return null;
  }
}

class UserAvatarView extends StatelessWidget {
  final String fullName;
  final String? avatarData;
  final double size;

  const UserAvatarView({
    super.key,
    required this.fullName,
    this.avatarData,
    this.size = 54,
  });

  @override
  Widget build(BuildContext context) {
    final imageBytes = decodeAvatarImageBytes(avatarData);
    final bgColor = parseAvatarPresetColor(avatarData) ?? AppColors.botanical;
    final initials = userInitials(fullName);

    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: bgColor,
        border: Border.all(
          color: AppColors.border,
          width: 1.5,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: imageBytes != null
          ? Image.memory(
              imageBytes,
              width: size,
              height: size,
              fit: BoxFit.cover,
              errorBuilder: (_, _, _) => _InitialsLabel(
                initials: initials,
                size: size,
              ),
            )
          : _InitialsLabel(initials: initials, size: size),
    );
  }
}

class _InitialsLabel extends StatelessWidget {
  final String initials;
  final double size;

  const _InitialsLabel({required this.initials, required this.size});

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Text(
        initials,
        style: TextStyle(
          color: Colors.white,
          fontSize: (size * 0.36).clamp(13.0, 32.0),
          fontWeight: FontWeight.w800,
          letterSpacing: 0.4,
        ),
      ),
    );
  }
}
