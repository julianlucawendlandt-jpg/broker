// Types of eslint.config.js for the boundary tests (test/lint), which probe its rules.
import type { Linter } from 'eslint';

export const architecture: Linter.Config;
export const stateOnly: Linter.Config;
export const libraries: Linter.Config[];
declare const config: Linter.Config[];
export default config;
