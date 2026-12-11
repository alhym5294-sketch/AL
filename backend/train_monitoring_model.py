"""
Training script for the MUQ monitoring system.

The uploaded dataset uses a classification layout:
    <dataset>/training_data/<label>/*.jpg
    <dataset>/validation_data/<label>/*.jpg
    <dataset>/testing_data/<label>/*.jpg

Ultralytics YOLO *detectors* need bounding-box labels which this dataset
does not have, so we train a YOLO *classifier* (yolov8n-cls) instead —
it consumes exactly this folder-per-class layout. The resulting
best.pt is picked up by monitoring/pretrained_models.py for inference.

Usage:
    python train_monitoring_model.py --dataset <path> --output <dir> [--epochs N]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys


def link_or_copy(src, dst):
    """Make dst point at src — junction on Windows (no admin needed),
    symlink on POSIX, copy as last resort."""
    if os.path.exists(dst):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', dst, src],
                           check=True, capture_output=True)
        else:
            os.symlink(src, dst, target_is_directory=True)
    except Exception:
        shutil.copytree(src, dst)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dataset', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--epochs', type=int, default=30)
    parser.add_argument('--imgsz', type=int, default=224)
    args = parser.parse_args()

    dataset = os.path.abspath(args.dataset)
    output = os.path.abspath(args.output)
    os.makedirs(output, exist_ok=True)

    train_src = os.path.join(dataset, 'training_data')
    val_src = os.path.join(dataset, 'validation_data')
    test_src = os.path.join(dataset, 'testing_data')

    def classes_in(path):
        if not os.path.isdir(path):
            return []
        return sorted(d for d in os.listdir(path)
                      if os.path.isdir(os.path.join(path, d)))

    classes = classes_in(train_src)
    if len(classes) < 2:
        print('ERROR: need at least 2 label folders with images under '
              'training_data (found: %s)' % (classes or 'none'), file=sys.stderr)
        return 1

    # YOLO classification expects <data>/train|val|test/<class>/*.jpg
    staging = os.path.join(output, '_cls_data')
    link_or_copy(train_src, os.path.join(staging, 'train'))
    # Fall back to the training split when no validation set exists.
    link_or_copy(val_src if classes_in(val_src) else train_src,
                 os.path.join(staging, 'val'))
    if classes_in(test_src):
        link_or_copy(test_src, os.path.join(staging, 'test'))

    from ultralytics import YOLO
    model = YOLO('yolov8n-cls.pt')
    results = model.train(
        data=staging,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=16,
        project=output,
        name='cls_model',
        exist_ok=True,
        verbose=True,
    )

    # Locate the trained weights and metrics.
    weights = os.path.join(output, 'cls_model', 'weights', 'best.pt')
    if not os.path.exists(weights):
        # Fall back to a recursive search.
        for root, _dirs, files in os.walk(output):
            if 'best.pt' in files:
                weights = os.path.join(root, 'best.pt')
                break

    metrics = getattr(results, 'results_dict', {}) or {}
    top1 = metrics.get('metrics/accuracy_top1')
    top5 = metrics.get('metrics/accuracy_top5')

    report = {
        'weights': weights if os.path.exists(weights) else None,
        'classes': classes,
        'epochs': args.epochs,
        'top1_accuracy': top1,
        'top5_accuracy': top5,
    }
    with open(os.path.join(output, 'results.json'), 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print('Training finished. Report: %s' % json.dumps(report))
    return 0 if report['weights'] else 1


if __name__ == '__main__':
    sys.exit(main())
