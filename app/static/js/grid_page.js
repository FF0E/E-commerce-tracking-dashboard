// A page that is only a grid (orders, rejected operations). Filters may arrive in the URL from a drill-down.
import { pageData } from './common.js';
import { PagedGrid } from './grid.js';

new PagedGrid(document.getElementById('grid'), pageData('grid')).init();
