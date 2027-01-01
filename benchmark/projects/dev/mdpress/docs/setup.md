# Setup

You need Node 20 or newer.

## 1. Install

```shell
npm install
```

## 2. Configure

The site name lives in `site.json`, which is not committed. Start from the example:

```shell
cp site.example.json site.json
```

## 3. Build

```shell
npm run build
```

The last line should read:

```
built 3 pages
```

## 4. Preview

This serves `dist/` on port 4173 until you stop it.

```shell
npm run serve
```

In another terminal, save the front page and check that the pages link to each other:

```shell
curl -sf http://localhost:4173/index.html -o preview.html
grep '<nav>' preview.html
```

You should see:

```
<nav><a href="about.html">About</a> <a href="error-budgets.html">Error budgets</a> <a href="index.html">Home</a></nav>
```
