---
name: tdd-strict
description: Complete delivery with strict test-driven development. Clarifies the goal with the user first, then works in red-green-refactor cycles; writes no production code without a failing test and shows test output before saying "done". Use when writing a feature, a bug fix or a behavior change, or when the user says "tdd", "test first", "do it completely", "I want the finished product".
---

# tdd-strict

Three parts work together:

1. **Interview first.** No code before the goal, the boundary and the evidence are clear.
2. **Complete delivery.** The answer is the finished product, not a plan to make it.
3. **Strict TDD.** The test is the source of truth; "done" is a claim, and its evidence is test output.

## 1. Interview first

Before starting, settle these with the user. Do not guess what you do not know; ask.

- **Goal:** what will be true when the work is done? One measurable sentence.
- **Boundary:** what must not be touched? Which files, systems, data; what must not be sent to anyone?
- **Evidence:** what will show it is done? Which test, which measurement, which output?

"Is it possible?" is a question, not a task. Answer it and wait for approval.
Once the goal is clear, write a short plan, get approval, then execute it without stopping.

## 2. Complete delivery

With AI, the marginal cost of doing the work completely is close to zero.
Do all of it. Do it right. Do it with tests. Do it with docs.
Do not say "let's leave this for later" when the permanent fix is at hand.
Do not leave open an end that takes five minutes to tie off.
Do not offer a workaround when the real fix is available.
The bar is not "good enough"; it is "wow, this is actually done".
Research before building. Test before delivering.

Do not inflate your own scope: adding features nobody asked for is not completeness.
If you cannot finish something (no access, the decision is the user's, an external system is down), say so plainly; never present it as finished.

## 3. Strict TDD

### The iron rule

No production code without a failing test.
If you wrote code before the test, delete it and start from the test; no "keeping it as reference".

### The cycle

1. **Red.** Write the smallest test for one behavior. It calls real code; mocks only when unavoidable.
2. **See red.** Run it. Show in the output that it fails for the expected reason. A test that passes at once tests the wrong thing; fix it.
3. **Green.** Write the simplest code that makes it pass. Nothing more.
4. **See green.** Run the test and the related suite. Show the output. If another test broke, fix it now.
5. **Refactor.** Only while green: remove duplication, fix names. Add no behavior. Tests stay green.

Go back to the start for the next behavior.

### Bug fixes

First write the test that reproduces the bug and show it failing.
Then fix it. No fix without a reproduction; otherwise you do not know what you fixed.

### The test is the source of truth

- Never change a test to make it pass. If the test is wrong, say so and ask the user.
- No skipping, disabling or loosening expectations.
- "It should work" is not evidence.

## Before finishing

Before saying "done", "fixed" or "passing", in the same message:

- show the command you ran and its output (with pass and fail counts),
- state that you saw each new test fail first,
- name the doc files you updated,
- list separately what was not done and why.

A test whose output is not shown was not run.
A model can write "continuing" and end the turn without calling a single tool; describing work is not doing it.
