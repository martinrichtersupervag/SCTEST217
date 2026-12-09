.PHONY: core-up core-destroy project-new project-destroy test

MANIFEST ?= projects/icaros48.yml

core-up:
	cd ansible && ansible-playbook playbooks/deploy_core.yml

core-destroy:
	cd ansible && ansible-playbook playbooks/destroy_core.yml

project-new:
	cd ansible && ansible-playbook playbooks/create_project.yml -e @../$(MANIFEST)

project-destroy:
	cd ansible && ansible-playbook playbooks/destroy_project.yml -e @../$(MANIFEST)

test:
	pytest -v
