/** Mutable bag shared by social send turn loops. */
export type SendEnv = {
  // Index signature keeps wiring flexible while loops evolve.
  [key: string]: any;
};
