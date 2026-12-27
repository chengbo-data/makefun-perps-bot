#!/usr/bin/env python3
"""Grader entrypoint: copy PREDICTED.json to /output/PREDICTED.json."""
import os
import shutil


def main():
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "PREDICTED.json")
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(src, "/output/PREDICTED.json")
    print("PREDICTED.json copied to /output/PREDICTED.json")


if __name__ == "__main__":
    main()
