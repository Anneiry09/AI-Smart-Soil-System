import 'package:flutter/material.dart';
import '../models/ai_recommendation.dart';

class AiDiagnosisCard extends StatelessWidget {
  final AiRecommendation recommendation;

  const AiDiagnosisCard({super.key, required this.recommendation});

  @override
  Widget build(BuildContext context) {
    final isErr = recommendation.isHardwareError;
    final scoreText = recommendation.healthScore != null
        ? '${recommendation.healthScore!.toStringAsFixed(0)}/100'
        : '--';

    return Card(
      elevation: 1.5,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                const Row(
                  children: [
                    Icon(Icons.psychology, color: Color(0xFF1B5E20), size: 22),
                    SizedBox(width: 8),
                    Text('Chẩn đoán AI & Gợi ý', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold)),
                  ],
                ),
                if (!isErr)
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: Colors.green.shade50,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: Colors.green.shade300),
                    ),
                    child: Text(
                      'Điểm: $scoreText',
                      style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold, color: Colors.green.shade800),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              recommendation.overallTitle,
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w600,
                color: isErr ? Colors.red.shade700 : const Color(0xFF1B2E23),
              ),
            ),
            if (isErr && recommendation.faultReasons.isNotEmpty) ...[
              const SizedBox(height: 8),
              ...recommendation.faultReasons.map(
                (r) => Padding(
                  padding: const EdgeInsets.only(bottom: 4),
                  child: Text('• $r', style: TextStyle(fontSize: 12, color: Colors.red.shade700)),
                ),
              ),
            ],
            if (!isErr && recommendation.pillars.isNotEmpty) ...[
              const Divider(height: 20),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: recommendation.pillars.map((p) {
                  final ok = p.status == 'TOT';
                  return Chip(
                    label: Text('${p.title}: ${p.statusVi}', style: const TextStyle(fontSize: 11)),
                    backgroundColor: ok ? Colors.green.shade50 : Colors.orange.shade50,
                    visualDensity: VisualDensity.compact,
                  );
                }).toList(),
              ),
            ],
            if (!isErr && recommendation.topCrops.isNotEmpty) ...[
              const SizedBox(height: 10),
              Text(
                'Cây trồng gợi ý: ${recommendation.topCrops.map((c) => c.cropNameVi).join(', ')}',
                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: Color(0xFF2E3E33)),
              ),
            ],
            if (!isErr && recommendation.actionPlan.isNotEmpty) ...[
              const Divider(height: 20),
              ...recommendation.actionPlan.take(3).map(
                (step) => Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('${step.step}. ', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 12)),
                      Expanded(
                        child: Text(
                          '${step.title} (${step.priorityVi}): ${step.detail}',
                          style: const TextStyle(fontSize: 12, color: Colors.black87),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
