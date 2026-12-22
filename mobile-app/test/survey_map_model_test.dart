import 'package:flutter_test/flutter_test.dart';
import 'package:latlong2/latlong.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/survey_map.dart';

void main() {
  group('SurveyAreaData & VoronoiCellData GeoJSON parsing', () {
    test('parses Polygon and MultiPolygon Voronoi cells, outliers, and excluded_low_accuracy', () {
      final json = {
        'area_m2': 142.6,
        'sample_count': 2,
        'buffer_m': 1.5,
        'hull_type': 'convex',
        'metric': 'moisture',
        'raw_hull': {
          'type': 'Polygon',
          'coordinates': [
            [
              [106.6200, 10.8200],
              [106.6205, 10.8200],
              [106.6205, 10.8205],
              [106.6200, 10.8200],
            ],
          ],
        },
        'boundary': {
          'type': 'Polygon',
          'coordinates': [
            [
              [106.6199, 10.8199],
              [106.6206, 10.8199],
              [106.6206, 10.8206],
              [106.6199, 10.8206],
              [106.6199, 10.8199],
            ],
          ],
        },
        'voronoi_cells': [
          {
            'batch_id': 101,
            'value': 61.5,
            'geometry': {
              'type': 'Polygon',
              'coordinates': [
                [
                  [106.6200, 10.8200],
                  [106.6203, 10.8200],
                  [106.6203, 10.8203],
                  [106.6200, 10.8203],
                  [106.6200, 10.8200],
                ],
              ],
            },
          },
          {
            'batch_id': 102,
            'value': 34.0,
            'geometry': {
              'type': 'MultiPolygon',
              'coordinates': [
                [
                  [
                    [106.6203, 10.8200],
                    [106.6206, 10.8200],
                    [106.6206, 10.8203],
                    [106.6203, 10.8203],
                    [106.6203, 10.8200],
                  ],
                ],
                [
                  [
                    [106.6203, 10.8204],
                    [106.6206, 10.8204],
                    [106.6206, 10.8206],
                    [106.6203, 10.8206],
                    [106.6203, 10.8204],
                  ],
                ],
              ],
            },
          },
        ],
        'points': [
          {
            'batch_id': 101,
            'telemetry_record_id': 501,
            'lat': 10.8201,
            'lon': 106.6201,
            'accuracy_m': 3.4,
            'coord_source': 'gps_filtered',
            'measured_at': '2026-12-14T08:00:00Z',
            'environment_label': 'Đất vườn thực tế',
            'point_label': 'Hố #1',
            'metrics': {
              'moisture': 61.5,
              'temperature': 27.5,
              'ec': 780.0,
              'ph': 6.4,
              'nitrogen': 55.0,
              'phosphorus': 35.0,
              'potassium': 90.0,
            },
            'ai_summary': {
              'health_score': 86.0,
              'health_code': 'TOT',
              'health_label_vi': 'Đất phì nhiêu tốt',
              'soil_profile_code': 'DAT_TRUNG_TINH_TOT',
              'profile_name': 'Đất trung tính giàu dinh dưỡng',
              'risk_level': 'LOW',
              'overall_title': 'Đất khỏe, cân bằng ẩm và dinh dưỡng',
              'overall_summary': 'Các chỉ số pH, độ ẩm và NPK nằm trong vùng thuận lợi.',
              'recommended_crops': [
                {'crop_vi': 'Lúa', 'confidence_percent': 88.5},
              ],
              'action_plan': [
                {'title': 'Duy trì chế độ tưới', 'detail': 'Giữ độ ẩm 50–65%'},
              ],
            },
            'data_quality': 'VALID',
            'is_outlier': false,
            'excluded_low_accuracy': false,
          },
          {
            'batch_id': 102,
            'telemetry_record_id': 502,
            'lat': 10.8205,
            'lon': 106.6205,
            'accuracy_m': 4.1,
            'coord_source': 'gps_filtered',
            'measured_at': '2026-12-14T08:05:00+00:00',
            'point_label': 'Hố #2',
            'metrics': {'moisture': 34.0, 'ph': 5.2},
            'ai_summary': null,
            'is_outlier': true,
            'excluded_low_accuracy': false,
          },
          {
            'batch_id': 103,
            'telemetry_record_id': 503,
            'lat': 10.8202,
            'lon': 106.6202,
            'accuracy_m': 19.5,
            'coord_source': 'gps_filtered',
            'measured_at': '2026-12-14T08:08:00Z',
            'point_label': 'Hố #3 (mờ)',
            'metrics': {'moisture': 50.0},
            'ai_summary': null,
            'is_outlier': false,
            'excluded_low_accuracy': true,
          },
        ],
        'outlier_batch_ids': [102],
      };

      final survey = SurveyAreaData.fromJson(json);
      expect(survey.areaM2, closeTo(142.6, 1e-6));
      expect(survey.sampleCount, 2);
      expect(survey.bufferM, 1.5);
      expect(survey.hullType, 'convex');
      expect(survey.rawHullPolygons.length, 1);
      expect(survey.boundaryPolygons.length, 1);
      expect(survey.outlierBatchIds, [102]);

      // Voronoi cells: Polygon (1 part) & MultiPolygon (2 parts)
      expect(survey.voronoiCells.length, 2);
      expect(survey.voronoiCells[0].batchId, 101);
      expect(survey.voronoiCells[0].polygons.length, 1);
      expect(survey.voronoiCells[0].containsPoint(const LatLng(10.82015, 106.62015)), isTrue);
      expect(survey.voronoiCells[0].containsPoint(const LatLng(10.8205, 106.6205)), isFalse);

      expect(survey.voronoiCells[1].batchId, 102);
      expect(survey.voronoiCells[1].polygons.length, 2);
      expect(survey.voronoiCells[1].containsPoint(const LatLng(10.8205, 106.62045)), isTrue);

      // Points & flags
      expect(survey.points.length, 3);
      expect(survey.points[0].metricValue('moisture'), 61.5);
      expect(survey.points[0].aiSummary?['health_score'], 86.0);
      expect(survey.points[0].dataQuality, 'VALID');
      expect(survey.points[0].aiHealthScore, 86.0);
      expect(survey.points[0].aiHealthCode, 'TOT');
      expect(survey.points[0].aiRiskLevel, 'LOW');
      expect(survey.points[0].aiHealthLabelVi, 'Đất phì nhiêu tốt');
      expect(survey.points[0].aiProfileName, 'Đất trung tính giàu dinh dưỡng');
      expect(survey.points[0].aiOverallTitle, 'Đất khỏe, cân bằng ẩm và dinh dưỡng');
      expect(survey.points[0].aiOverallSummary, contains('pH'));
      expect(survey.points[0].aiRecommendedCrops.length, 1);
      expect(survey.points[0].aiActionPlan.length, 1);
      expect(survey.points[1].isOutlier, isTrue);
      expect(survey.points[2].excludedLowAccuracy, isTrue);
      expect(survey.points[2].accuracyM, 19.5);
      expect(survey.findPointByBatchId(103)?.pointLabel, 'Hố #3 (mờ)');
    });
  });

  group('SoilBatchItem & DeviceControlState active_batch_id', () {
    test('parses UNLOCATED, PENDING_GPS, and DRAFT batches cleanly', () {
      final unlocated = SoilBatchItem.fromJson({
        'id': 11,
        'device_id': 'ESP32_SOIL_01',
        'control_epoch': 4,
        'batch_seq': 0,
        'mode': 'SINGLE_BATCH',
        'zone_id': 2,
        'telemetry_record_id': 88,
        'sample_status': 'READY',
        'location_status': 'UNLOCATED',
        'lat': null,
        'lon': null,
        'accuracy_m': null,
        'coord_source': null,
        'started_at': '2026-12-14T08:00:00Z',
        'completed_at': '2026-12-14T08:00:45Z',
        'metrics': {
          'moisture': 55.2,
          'ph': 6.3,
          'ec': 810.0,
          'environment_label': 'Vườn A',
        },
      });
      expect(unlocated.locationStatus, 'UNLOCATED');
      expect(unlocated.locationStatusLabelVi, 'Chưa có vị trí');
      expect(unlocated.metricValue('moisture'), 55.2);
      expect(unlocated.environmentLabel, 'Vườn A');

      final pending = SoilBatchItem.fromJson({
        'id': 12,
        'device_id': 'ESP32_SOIL_01',
        'control_epoch': 5,
        'batch_seq': 0,
        'mode': 'SINGLE_BATCH',
        'sample_status': 'READY',
        'location_status': 'PENDING_GPS',
      });
      expect(pending.locationStatus, 'PENDING_GPS');
      expect(pending.locationStatusLabelVi, 'Chờ GPS');

      final draft = SoilBatchItem.fromJson({
        'id': 13,
        'device_id': 'ESP32_SOIL_01',
        'control_epoch': 6,
        'batch_seq': 0,
        'mode': 'SINGLE_BATCH',
        'sample_status': 'READY',
        'location_status': 'DRAFT',
        'lat': 10.8231,
        'lon': 106.6297,
        'accuracy_m': 4.8,
        'coord_source': 'gps_filtered',
      });
      expect(draft.locationStatus, 'DRAFT');
      expect(draft.locationStatusLabelVi, 'Nháp chờ xác nhận');
      expect(draft.lat, closeTo(10.8231, 1e-6));
      expect(draft.accuracyM, 4.8);
    });

    test('DeviceControlState parses active_batch_id', () {
      final state = DeviceControlState.fromJson({
        'device_id': 'ESP32_SOIL_01',
        'is_measuring': true,
        'mode': 'SINGLE_BATCH',
        'control_epoch': 7,
        'is_online': true,
        'active_batch_id': 42,
      });
      expect(state.activeBatchId, 42);
    });
  });
}
