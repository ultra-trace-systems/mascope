# Mascope

Mascope is a web application for analysing high-resolution mass spectrometry
data from Orbitrap, Tofwerk TOF and Ionicon PTR-TOF instruments. It takes the
raw files an instrument writes, detects and calibrates the peaks in them, and
matches the peaks against the compounds you are looking for, scoring each match
on mass accuracy, isotope pattern and intensity. You browse and compare the
results across samples and batches in the browser, or load them into a notebook
with the Python SDK.

## Where to start

| You are... | Start here |
| --- | --- |
| **New here** - your organisation runs Mascope and you have an account | [First steps in the app](getting-started/first-steps.md) - sign in, find your way around, set up a workspace |
| **Curious** - want to see it with real data | [Run the demo](getting-started/index.md) - Mascope on your machine with a demo dataset |
| **A scientist** - want to analyse your data | [Concepts](concepts/index.md), then [Guides](guides/index.md) |
| **An instrument operator** | [Instruments & acquisition](instruments/index.md) |
| **An SDK / notebook user** | [SDK & API](sdk/index.md) |

!!! note "This is the user documentation"
    Developer and contributor docs (building the monorepo, runtime internals)
    live in [`docs/dev/` on GitHub](https://github.com/ultra-trace-systems/mascope/tree/master/docs/dev).
    Hosting/deployment is covered in
    [Hosting & deployment](https://github.com/ultra-trace-systems/mascope/blob/master/docs/hosting.md), and the
    [demo dataset](https://github.com/ultra-trace-systems/mascope/blob/master/docs/demo_dataset.md) has its own guide.

## Citing Mascope

If you use Mascope in your research, please cite the accompanying paper:

> Shcherbinin, A., Shen, J., Kausiala, O., et al. (2026). Networked Open-Source
> Infrastructure for Scalable Analysis of Chemical Ionization Mass Spectrometry
> Data. *ChemRxiv*. <https://doi.org/10.26434/chemrxiv.15005713/v1>

Full author list and machine-readable metadata are in
[`CITATION.cff`](https://github.com/ultra-trace-systems/mascope/blob/master/CITATION.cff)
(GitHub's "Cite this repository" button).
