# 0006. Bank watchlist with two separate checks and a sealed forecast

Status: Accepted

## Context

The failure dataset had a good model score (ROC AUC 0.93 out of time), but a score does not say what to do. Users need to know
whom to review, how many, and when not to trust the list. In a backtest the model ranked Silicon Valley Bank safer
than most banks 71 days before it failed, because it had learned from failures caused by bad loans.

## Decision

- Judge the list by its use: failures caught for a fixed number of reviews, next to two single-ratio lists of the same size.
- Load the fair values of bank securities from FDIC as a dataset of their own (`fdic_securities`) and keep the hidden-loss
  check apart from the model. As model features the fair values did not improve the result.
- Read only published snapshots and store their ids with the scores, so any list can be rebuilt.
- Average five models, because one random sample moved the result by up to four banks of 58.
- Publish only aggregate results and banks that have failed. Naming operating banks as risky in public could harm them,
  and the evidence is not strong enough for that.
- Publish a fingerprint of each quarter's list before the outcomes are known.

## Consequences

- The result includes the cases where a simple ratio is as good and the failures that both checks miss.
- The hidden-loss check rests on few failures and hindsight. Only the forward test can confirm it.
- A run takes about 3.5 minutes on a laptop.
