# Learned incident routing

The optional routing model supplements deterministic findings, never overrides them or acts on infrastructure. Multiple log lines can receive distinct topic suggestions, with original row references, or abstain.

    pip install -r requirements-ml.txt
    python -m unittest discover -s ml_tests -v
    python ml_route.py
    python ml_route.py --predict sanitized.log

Pandas builds a labeled synthetic corpus (40 independent scenario templates, 12 repeated service/request variants each). Three stratified group folds isolate scenario templates. A word/character TF-IDF feature union and class-weighted logistic regression learn a four-class classifier (database, API, queue, normal) from text. The existing rule classifier is a comparator, not a ground truth source. JSON metrics include macro F1, per-class precision/recall/F1, confusion matrix, abstention coverage and accuracy among accepted examples. The confidence threshold 0.65 is predefined, not optimized on the test fold. Scores are not calibrated probabilities of correctness; out-of-domain input can be confidently wrong.

For realistic data supply `--csv labeled.csv` with group,label,text; assign all variants of the same incident/template/service family to one group, use sanitized independent labels and include all four categories. Duplicate text must not straddle groups. Train separately from production worker jobs. Reported metrics are on held-out groups, and the exported classifier is a separate all-data fit.

## Worker integration

    export ML_ROUTER_ARTIFACT="$PWD/ml_artifacts/router.joblib"
    python worker.py

Start the API/storage/broker using the existing local demo instructions. Only the worker needs ML dependencies. The result includes ml_routing with a status and up to 200 nonempty numbered lines (first 1,000 characters per line). Rules and optional Ollama suggestions remain unchanged. ML load or inference errors return unavailable and preserve rules. Model loads once per process; restart the worker after replacing it. Use only trusted local joblib artifacts, never accept model files through job submissions.

Synthetic corpus results do not establish incident classification accuracy. Validate on genuinely unseen service logs, calibrate abstention on separate validation data, evaluate drift and monitor false-negative rates before using a classifier for operational decisions. Existing Docker image is not expanded to install ML dependencies or mount artifacts.
