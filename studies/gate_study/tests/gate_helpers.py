from gatestudy import gate


def seq(g, delta_star, alpha=0.05, power_target=0.8):
    return gate.sequential(g, delta_star, alpha, power_target, (5, 10, 15, 20), 0.4)
