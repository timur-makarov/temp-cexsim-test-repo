// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./SimpleAccount.sol";
import "./IEntryPoint.sol";

/**
 * @title SimpleAccountFactory
 * @notice Factory contract that deploys SimpleAccount instances using CREATE2.
 */
contract SimpleAccountFactory {
    IEntryPoint public immutable entryPoint;

    event AccountCreated(address indexed account, address indexed owner, uint256 salt);

    constructor(IEntryPoint _entryPoint) {
        require(address(_entryPoint) != address(0), "SimpleAccountFactory: invalid entryPoint");
        entryPoint = _entryPoint;
    }

    /**
     * @notice Create an account, and return its address. Returns existing address if already deployed.
     */
    function createAccount(address owner, uint256 salt) public returns (SimpleAccount ret) {
        address addr = getAddress(owner, salt);
        uint256 codeSize = addr.code.length;
        if (codeSize > 0) {
            return SimpleAccount(payable(addr));
        }
        ret = new SimpleAccount{salt: bytes32(salt)}(entryPoint, owner);
        emit AccountCreated(address(ret), owner, salt);
    }

    /**
     * @notice Calculate the counterfactual address of this account as it would be returned by createAccount()
     */
    function getAddress(address owner, uint256 salt) public view returns (address) {
        bytes memory creationCode = type(SimpleAccount).creationCode;
        bytes memory bytecode = abi.encodePacked(creationCode, abi.encode(entryPoint, owner));
        bytes32 hash = keccak256(
            abi.encodePacked(
                bytes1(0xff),
                address(this),
                bytes32(salt),
                keccak256(bytecode)
            )
        );
        return address(uint160(uint256(hash)));
    }
}
