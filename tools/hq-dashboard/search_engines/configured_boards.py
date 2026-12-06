"""Read the profile's starting Greenhouse, Lever and Ashby boards."""

LABEL = 'Configured employer boards'


def read(execute, queries, settings):
    return execute('configured_boards', queries)
