// Dev-only gallery route. Register it in router/index.js with:
//   import { fxRoutes } from '../components/fx/routes.js'
//   const routes = [ ...fxRoutes, /* existing routes */ ]
// In a production build import.meta.env.DEV is false, the list is empty and the gallery chunk is not emitted.
export const fxRoutes = import.meta.env?.DEV
  ? [{ path: '/workspace/dev/fx', name: 'FxGallery', component: () => import('./FxGallery.vue'), meta: { dev: true } }]
  : []
