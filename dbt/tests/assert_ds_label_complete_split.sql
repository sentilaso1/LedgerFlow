-- Only rows with a fully observed label window may be in train/test/oot; the rest are unlabelled (or embargo).
select cert, as_of_date, split, label_complete
from {{ ref('bank_failure_features') }}
where (split in ('train', 'test', 'oot') and not label_complete)
    or (split = 'unlabelled' and label_complete)
