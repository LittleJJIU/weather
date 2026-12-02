from .tasks import rate_metric


def classification_metrics(rows, expected="expected", predicted="predicted"):
    usable = [row for row in rows if row.get(expected) is not None and row.get(predicted) is not None]
    labels = sorted({row[expected] for row in usable} | {row[predicted] for row in usable}, key=str)
    correct = sum(row[expected] == row[predicted] for row in usable)
    per_class = {}
    for label in labels:
        tp = sum(row[expected] == label and row[predicted] == label for row in usable)
        fp = sum(row[expected] != label and row[predicted] == label for row in usable)
        fn = sum(row[expected] == label and row[predicted] != label for row in usable)
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = (2 * precision * recall / (precision + recall)
              if precision is not None and recall is not None and precision + recall else None)
        per_class[str(label)] = {"precision": precision, "recall": recall, "f1": f1,
                                 "tp": tp, "fp": fp, "fn": fn}
    macro_values = [item["f1"] for item in per_class.values() if item["f1"] is not None]
    return {
        "accuracy": rate_metric(correct, len(usable), scope="samples with expected and predicted labels"),
        "macro_f1": sum(macro_values) / len(macro_values) if macro_values else None,
        "per_class": per_class,
        "excluded_missing": len(rows) - len(usable),
    }
