import 'package:flutter/material.dart';
import 'app_shell_screen.dart';

/// Giữ tên lớp DashboardScreen làm điểm vào tương thích, trỏ trực tiếp tới AppShellScreen 4 tab.
class DashboardScreen extends StatelessWidget {
  const DashboardScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return const AppShellScreen();
  }
}
