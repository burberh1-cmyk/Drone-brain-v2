# 02 Change

**Reads:** the change's file from 01, `icm/references/safety.md`, and only the code files it names.

**Does**

1. Write a test that fails because of the bug, in `tests/test_drone.py`.
2. Make the smallest change that fixes the cause. Match the style around it: plain words, short comments that say why.
3. Leave other problems alone. Add them to `icm/STATUS.md`.
4. New saved numbers go in `settings`, with limits, and are written to a `.new` file first, then swapped in.

**Writes:** the code, the test, and a "Changed" part in the change's file.

**Done when:** the new test passes and the change still reads as one idea.
