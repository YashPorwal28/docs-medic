# pantry

Kitchen stock from the terminal. npm workspaces: `packages/core` holds the logic and recipes, `packages/cli` the command.

```bash
git clone https://github.com/tnakamura/pantry.git
cd pantry
npm install
npm run build
npm test
```

`npm run build` compiles `recipes.yaml` into the core package. Run it again after editing recipes.

## Use

```bash
npm run pantry -- add rice 500g
npm run pantry -- add eggs 6
npm run pantry -- cook fried-rice
npm run pantry -- list
```

Expected output of `list`:

```
eggs  4
rice  300g
```

Stock is saved in `pantry.json`.
