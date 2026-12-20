import {readFileSync} from "node:fs";

// Keep Vite's ?raw imports inert when the test bundles the private video viewer.
export const rawFixture={
  name:"raw-fixture",
  setup(build){
    build.onLoad({filter:/.*/,namespace:"file"},args=>args.suffix==="?raw"
      ?{loader:"text",contents:readFileSync(args.path,"utf8")}:undefined);
  }
};
