# A quadratic in three representations

The **square** of a number is always *non-negative*. For example, `square(-2)` returns 4. A negative input is ~~a negative output~~ a positive output.

> Follow the point from left to right and watch its height.

## Values

| Input | Square |
|:------|-------:|
| −2    | 4      |
| 0     | 0      |
| 2     | 4      |

1. Choose an input.
2. Multiply it by itself.
   - Positive and negative inputs can have the same square.

- [x] Plot the values
- [ ] Predict the next value

![Parabola with a point on the right branch](/img/markdown-fixture/parabola.png)

[Watch the point move along the parabola](/img/markdown-fixture/parabola.webm)

## Diagram

```mermaid
flowchart LR
    A[Choose x] --> B[Multiply x by itself]
    B --> C[Plot the point]
```

---

## Formula and code

Inline math: $y=x^2$.

$$
x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}
$$

The same formula with the delimiters most models write:

\[
x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}
\]

Its discriminant is \(\Delta = b^2-4ac\).

The book costs $5 and the pen costs $10.

```python
def square(x):
    return x * x
```

[Open the graph image](/img/markdown-fixture/parabola.png)
